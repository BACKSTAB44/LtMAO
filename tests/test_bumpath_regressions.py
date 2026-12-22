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

            empty_dir = os.path.join(output, "assets", "empty", "nested")
            os.makedirs(empty_dir, exist_ok=True)
            with patch.object(
                bumpath.os, "walk", wraps=os.walk
            ) as walk:
                count = self.engine._write_files_manifest(output)

            self.assertEqual(walk.call_count, 1)
            # The manifest writer does not own directory cleanup; Bumpath
            # performs that as a separate bottom-up pass after writing it.
            self.assertTrue(
                os.path.isdir(os.path.join(output, "assets", "empty", "nested"))
            )
            manifest_path = os.path.join(output, "files.txt")
            with open(manifest_path, "r", encoding="utf-8") as handle:
                manifest_paths = set(handle.read().splitlines())

            self.assertEqual(count, len(expected_paths))
            self.assertEqual(manifest_paths, expected_paths)


    def test_source_key_caches_repeated_missing_path_hashes(self):
        path = "assets/characters/rengar/animations/base_idle.anm"
        with patch.object(
            bumpath.WADHasher, "raw_to_hex", return_value="missing-key"
        ) as hasher:
            for _ in range(5):
                self.assertIsNone(self.engine._source_key(path))
        hasher.assert_called_once_with(path)

    def test_source_key_cache_is_invalidated_when_new_source_is_added(self):
        relative_path = "assets/characters/rengar/animations/base_idle.anm"
        with tempfile.TemporaryDirectory() as source:
            full_path = os.path.join(source, *relative_path.split("/"))
            os.makedirs(os.path.dirname(full_path), exist_ok=True)
            with open(full_path, "wb") as handle:
                handle.write(b"animation")

            with patch.object(
                bumpath.WADHasher,
                "raw_to_hex",
                side_effect=lambda value: "key:" + bumpath._relative_path(value),
            ):
                self.assertIsNone(self.engine._source_key(relative_path))
                self.engine.add_source_dirs([source])
                self.assertIsNotNone(self.engine._source_key(relative_path))

    def test_repath_cache_reuses_hashed_file_transformations_and_side_effects(self):
        path = "assets/characters/rengar/animations/base_idle.anm"
        self.engine._repath_value_cache = {}
        first_map = {}
        second_map = {}
        with (
            patch.object(self.engine, "_resolve_path", return_value=path) as resolve,
            patch.object(self.engine, "_source_key", return_value="source-key"),
            patch.object(
                bumpath.WADHasher, "raw_to_hex", return_value="fedcba9876543210"
            ) as encode,
        ):
            first = self.engine._repath_typed_value(
                "0123456789abcdef", bumpath.BINType.FILE, "default", {}, first_map
            )
            second = self.engine._repath_typed_value(
                "0123456789abcdef", bumpath.BINType.FILE, "default", {}, second_map
            )

        self.assertEqual(first, "fedcba9876543210")
        self.assertEqual(second, first)
        self.assertEqual(second_map, first_map)
        resolve.assert_called_once()
        encode.assert_called_once()

    def test_bumpath_emits_flushed_start_log_before_hash_loading(self):
        events = []
        engine = bumpath.Bum()
        engine.source_bins = {"selected": True}
        engine.source_files = {
            "selected": (
                "root.bin",
                "data/characters/rengar/skins/skin0.bin",
            )
        }

        def record_print(*args, **kwargs):
            events.append(("print", args[0], kwargs))

        def record_hash_load():
            events.append(("hash_load",))

        empty_bin = SimpleNamespace(links=[], entries=[], patches=[])
        with tempfile.TemporaryDirectory() as output:
            with (
                patch("builtins.print", side_effect=record_print),
                patch.object(
                    bumpath.hash_helper.Storage,
                    "read_all_hashes",
                    side_effect=record_hash_load,
                ),
                patch.object(bumpath.hash_helper.Storage, "free_all_hashes"),
                patch.object(bumpath.hash_helper.Storage, "hashtables", {}),
                patch.object(bumpath, "_read_bin", return_value=empty_bin),
                patch.object(bumpath, "_write_bin"),
                patch.object(engine, "_repath_bin_contents"),
                patch.object(engine, "_collect_references_for_bin", return_value=set()),
            ):
                engine.bum(
                    output,
                    split_vfx=False,
                    keep_hash_cache=True,
                )

        self.assertGreaterEqual(len(events), 2)
        self.assertEqual(events[0][0], "print")
        self.assertIn("bumpath: Start:", events[0][1])
        self.assertTrue(events[0][2].get("flush"))
        self.assertEqual(events[1][0], "hash_load")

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

    def test_repath_bin_contents_preserves_dependency_link_paths(self):
        module = bumpath.pyRitoFile.bin
        link_paths = [
            "data/characters/rengar/animations/skin0.bin",
            "DATA/Rengar_vfx_skin0.bin",
        ]
        bin_file = SimpleNamespace(
            links=list(link_paths),
            entries=[
                SimpleNamespace(
                    hash="11111111",
                    data=[
                        module.BINField(
                            hash="22222222",
                            type=module.BINType.STRING,
                            data="assets/characters/rengar/skins/body.skn",
                        )
                    ],
                )
            ],
            patches=[],
        )

        self.engine._repath_bin_contents(bin_file, {}, {})

        self.assertEqual(bin_file.links, link_paths)
        self.assertEqual(
            bin_file.entries[0].data[0].data,
            "assets/bum/characters/rengar/skins/body.skn",
        )

    def test_vfx_split_moves_linked_vfx_and_support_entries(self):
        module = bumpath.pyRitoFile.bin
        with tempfile.TemporaryDirectory() as output:
            bin_path = os.path.join(
                output, "data", "characters", "rengar", "skins", "skin0.bin"
            )
            root_vfx = SimpleNamespace(
                hash="00000001",
                type="vfx-class",
                data=[],
            )
            regular_entry = SimpleNamespace(
                hash="00000002",
                type="regular-class",
                data=[
                    module.BINField(
                        hash="00000011",
                        type=module.BINType.LINK,
                        data="11111111",
                    ),
                    module.BINField(
                        hash="00000012",
                        type=module.BINType.LINK,
                        data="33333333",
                    ),
                    module.BINField(
                        hash="00000013",
                        type=module.BINType.LINK,
                        data="44444444",
                    ),
                    module.BINField(
                        hash="00000014",
                        type=module.BINType.LINK,
                        data="22222222",
                    ),
                ],
            )
            parsed = SimpleNamespace(
                entries=[root_vfx, regular_entry],
                links=[
                    "data/characters/rengar/rengar.bin",
                    "data/characters/rengar/animations/skin0.bin",
                    "data/characters/rengar/old_base_ssw.bin",
                    "data/characters/rengar/old_allskins.bin",
                ],
                patches=[],
            )
            animation_entry = SimpleNamespace(
                hash="11111111",
                type="animation-class",
                data=[],
            )
            old_base_vfx = [
                SimpleNamespace(hash="aaaa0001", type="vfx-class", data=[]),
                SimpleNamespace(hash="aaaa0002", type="vfx-class", data=[]),
            ]
            old_allskins_vfx = [
                SimpleNamespace(hash="bbbb0001", type="vfx-class", data=[]),
                SimpleNamespace(hash="bbbb0002", type="vfx-class", data=[]),
            ]
            texture_resource = SimpleNamespace(
                hash="33333333", type="texture-resource", data=[]
            )
            contextual_action = SimpleNamespace(
                hash="44444444", type="contextual-action", data=[]
            )
            linked_bins = {
                "character-root": SimpleNamespace(
                    entries=[], links=[], patches=[]
                ),
                "animation": SimpleNamespace(
                    entries=[animation_entry], links=[], patches=[]
                ),
                "old-base": SimpleNamespace(
                    entries=list(old_base_vfx), links=[], patches=[]
                ),
                "old-allskins": SimpleNamespace(
                    entries=old_allskins_vfx + [
                        texture_resource, contextual_action
                    ],
                    links=[],
                    patches=[],
                ),
            }
            source_keys = {
                "data/characters/rengar/rengar.bin": "character-root",
                "data/characters/rengar/animations/skin0.bin": "animation",
                "data/characters/rengar/old_base_ssw.bin": "old-base",
                "data/characters/rengar/old_allskins.bin": "old-allskins",
            }
            output_bins = {}

            with (
                patch.object(
                    bumpath.BINHasher,
                    "raw_to_hex",
                    return_value="vfx-class",
                ),
                patch.object(
                    self.engine,
                    "_source_key",
                    side_effect=lambda path: source_keys.get(
                        bumpath._relative_path(path)
                    ),
                ),
            ):
                split_path = self.engine._split_vfx_bin(
                    bin_path,
                    output,
                    bin_file=parsed,
                    linked_bin_files=linked_bins,
                    write=False,
                    output_bin_objects=output_bins,
                )

                reachable = self.engine._reachable_bin_keys(
                    ["root"],
                    {"root": parsed, **linked_bins},
                    {"root": output_bins[split_path]},
                )

            self.assertEqual(
                parsed.links,
                [
                    "data/characters/rengar/rengar.bin",
                    "data/characters/rengar/animations/skin0.bin",
                    "DATA/Rengar_vfx_skin0.bin",
                ],
            )
            self.assertEqual(
                parsed.entries,
                [regular_entry, texture_resource, contextual_action],
            )
            self.assertEqual(
                output_bins[split_path].entries,
                [root_vfx, *old_base_vfx, *old_allskins_vfx],
            )
            self.assertEqual(linked_bins["old-base"].entries, [])
            self.assertEqual(linked_bins["old-allskins"].entries, [])
            self.assertEqual(reachable, {"root", "animation"})

    def _build_linked_vfx_fixture(self, source):
        module = bumpath.pyRitoFile.bin
        vfx_type = module.BINHasher.raw_to_hex("vfxsystemdefinitiondata")
        skin_type = module.BINHasher.raw_to_hex("SkinCharacterDataProperties")
        animation_type = module.BINHasher.raw_to_hex("animationGraphData")
        texture_type = module.BINHasher.raw_to_hex("TextureResource")
        contextual_type = module.BINHasher.raw_to_hex("ContextualActionData")

        def entry(entry_hash, entry_type, fields=None):
            return module.BINEntry(
                hash=entry_hash,
                type=entry_type,
                data=list(fields or ()),
            )

        def link_field(field_hash, target_hash):
            return module.BINField(
                hash=field_hash,
                type=module.BINType.LINK,
                data=target_hash,
            )

        paths = {
            "root": "data/characters/rengar/skins/skin0.bin",
            "character": "data/characters/rengar/rengar.bin",
            "animation": "data/characters/rengar/animations/skin0.bin",
            "old_base": "data/characters/rengar/old_base_ssw.bin",
            "old_allskins": "data/characters/rengar/old_allskins.bin",
        }

        def write_bin(key, links, entries):
            path = os.path.join(source, *paths[key].split("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            module.BIN(
                signature="PROP",
                version=3,
                is_patch=False,
                links=links,
                entries=entries,
                patches=[],
            ).write(path)
            return path

        write_bin("character", [], [])
        write_bin(
            "animation",
            [],
            [entry("11111111", animation_type)],
        )
        old_base_entries = [
            entry(f"aaaa{i:04x}", vfx_type) for i in range(14)
        ]
        write_bin("old_base", [], old_base_entries)

        old_allskins_entries = [
            entry(f"bbbb{i:04x}", vfx_type) for i in range(18)
        ]
        old_allskins_entries.extend([
            entry("33333333", texture_type),
            entry("44444444", contextual_type),
        ])
        write_bin("old_allskins", [], old_allskins_entries)

        root_entries = [
            entry(
                "22222222",
                skin_type,
                [
                    link_field("00000011", "11111111"),
                    link_field("00000012", "33333333"),
                    link_field("00000013", "44444444"),
                ],
            ),
            entry("22222223", vfx_type),
        ]
        write_bin(
            "root",
            [
                paths["character"],
                paths["animation"],
                paths["old_base"],
                paths["old_allskins"],
            ],
            root_entries,
        )
        return paths, {
            "vfx_type": vfx_type,
            "old_base_vfx_count": len(old_base_entries),
            "old_allskins_vfx_count": 18,
        }

    def _run_linked_vfx_export(self, combine_linked, split_vfx):
        module = bumpath.pyRitoFile.bin
        with tempfile.TemporaryDirectory() as source, tempfile.TemporaryDirectory() as output:
            paths, expected = self._build_linked_vfx_fixture(source)
            engine = bumpath.Bum()
            with patch.object(
                bumpath.WADHasher,
                "raw_to_hex",
                side_effect=lambda value: "key:" + bumpath._relative_path(value),
            ):
                engine.add_source_dirs([source])
            root_key = engine._source_key(paths["root"])
            engine.source_bins[root_key] = True

            with (
                patch.object(
                    bumpath.WADHasher,
                    "raw_to_hex",
                    side_effect=lambda value: "key:" + bumpath._relative_path(value),
                ),
                patch.object(bumpath.hash_helper.Storage, "read_all_hashes"),
                patch.object(bumpath.hash_helper.Storage, "free_all_hashes"),
                patch.object(bumpath.hash_helper.Storage, "hashtables", {
                    key: {} for key in bumpath.hash_helper.ALL_HASHES
                }),
            ):
                result = engine.bum(
                    output,
                    ignore_missing=True,
                    combine_linked=combine_linked,
                    split_vfx=split_vfx,
                    keep_hash_cache=True,
                )

            def output_path(key):
                return os.path.join(output, *paths[key].split("/"))

            root_output = module.BIN().read(output_path("root"))
            child_files = {
                key: os.path.exists(output_path(key))
                for key in ("animation", "old_base", "old_allskins")
            }
            # The physical filename is lowercase; the BIN dependency link
            # deliberately preserves the engine-facing DATA/ capitalization.
            split_output = os.path.join(output, "data", "rengar_vfx_skin0.bin")
            vfx_output_exists = os.path.isfile(split_output)
            vfx_count = None
            if vfx_output_exists:
                vfx_count = len(module.BIN().read(split_output).entries)
            return {
                "result": result,
                "root_links": root_output.links,
                "root_entry_count": len(root_output.entries),
                "root_entry_hashes": {entry.hash for entry in root_output.entries},
                "child_files": child_files,
                "vfx_output_exists": vfx_output_exists,
                "vfx_entry_count": vfx_count,
                "expected_vfx_count": 1 + expected["old_base_vfx_count"] + expected["old_allskins_vfx_count"],
            }

    def test_bumpath_split_vfx_extracts_linked_vfx_and_removes_empty_companions_end_to_end(self):
        result = self._run_linked_vfx_export(
            combine_linked=False,
            split_vfx=True,
        )
        self.assertEqual(
            result["root_links"],
            [
                "data/characters/rengar/rengar.bin",
                "data/characters/rengar/animations/skin0.bin",
                "DATA/Rengar_vfx_skin0.bin",
            ],
        )
        self.assertEqual(
            result["child_files"],
            {"animation": True, "old_base": False, "old_allskins": False},
        )
        self.assertTrue(result["vfx_output_exists"])
        self.assertEqual(
            result["vfx_entry_count"],
            result["expected_vfx_count"],
        )
        self.assertEqual(result["root_entry_count"], 3)
        self.assertTrue({"33333333", "44444444"}.issubset(result["root_entry_hashes"]))

    def test_bumpath_combine_linked_moves_companions_into_root_and_removes_files_end_to_end(self):
        result = self._run_linked_vfx_export(
            combine_linked=True,
            split_vfx=False,
        )
        self.assertEqual(
            result["root_links"],
            ["data/characters/rengar/rengar.bin"],
        )
        self.assertEqual(
            result["child_files"],
            {"animation": False, "old_base": False, "old_allskins": False},
        )
        self.assertFalse(result["vfx_output_exists"])
        self.assertEqual(
            result["root_entry_count"],
            1 + 1 + 1 + 14 + 18 + 2,
        )
        self.assertEqual(result["result"]["combined"], 3)

    def test_bumpath_combine_and_split_vfx_preserves_working_combined_workflow(self):
        result = self._run_linked_vfx_export(
            combine_linked=True,
            split_vfx=True,
        )
        self.assertEqual(
            result["root_links"],
            [
                "data/characters/rengar/rengar.bin",
                "DATA/Rengar_vfx_skin0.bin",
            ],
        )
        self.assertEqual(
            result["child_files"],
            {"animation": False, "old_base": False, "old_allskins": False},
        )
        self.assertTrue(result["vfx_output_exists"])
        self.assertEqual(result["vfx_entry_count"], result["expected_vfx_count"])
        self.assertEqual(result["root_entry_count"], 4)
        self.assertEqual(result["result"]["combined"], 3)
        self.assertEqual(result["result"]["vfx_split"], 1)

    def test_bumpath_without_combine_or_vfx_split_preserves_linked_bins(self):
        result = self._run_linked_vfx_export(
            combine_linked=False,
            split_vfx=False,
        )
        self.assertEqual(
            result["root_links"],
            [
                "data/characters/rengar/rengar.bin",
                "data/characters/rengar/animations/skin0.bin",
                "data/characters/rengar/old_base_ssw.bin",
                "data/characters/rengar/old_allskins.bin",
            ],
        )
        self.assertEqual(
            result["child_files"],
            {"animation": True, "old_base": True, "old_allskins": True},
        )
        self.assertFalse(result["vfx_output_exists"])
        self.assertEqual(result["root_entry_count"], 2)
        self.assertEqual(result["result"]["combined"], 0)
        self.assertEqual(result["result"]["vfx_split"], 0)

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


    def test_source_selector_groups_only_root_skin_bins_across_character_folders(self):
        with tempfile.TemporaryDirectory() as source:
            included = (
                "data/characters/rengar/skins/Skin0.bin",
                "data/characters/rengar_alt/skins/skin0.bin",
                "data/characters/rengar/skins/Skin2.bin",
            )
            indexed_but_not_selectable = (
                "data/characters/rengar/skins/shared.bin",
                "data/characters/rengar/rengar.bin",
                "data/characters/rengar/skins/effects/skin3.bin",
                "assets/characters/rengar/skins/skin4.bin",
            )
            for relative in included + indexed_but_not_selectable:
                full = os.path.join(source, *relative.split("/"))
                os.makedirs(os.path.dirname(full), exist_ok=True)
                with open(full, "wb") as handle:
                    handle.write(b"BIN")

            with patch.object(
                bumpath.WADHasher,
                "raw_to_hex",
                side_effect=lambda path: "key:" + path,
            ):
                self.engine.add_source_dirs([source])
                indexed_keys = {
                    bumpath.unify_path(relative)
                    for relative in indexed_but_not_selectable
                    if relative.endswith(".bin")
                    and not bumpath.is_character_bin(relative)
                }

            self.assertEqual(set(self.engine.source_skins), {0, 2})
            skin0_paths = {
                self.engine.source_files[key][1]
                for key in self.engine.source_skins[0]
            }
            self.assertEqual(skin0_paths, {
                "data/characters/rengar/skins/skin0.bin",
                "data/characters/rengar_alt/skins/skin0.bin",
            })
            self.assertEqual(
                self.engine.source_files[self.engine.source_skins[2][0]][1],
                "data/characters/rengar/skins/skin2.bin",
            )
            # Every non-champion-root BIN remains indexed for linked reads.
            self.assertTrue(indexed_keys.issubset(self.engine.source_bins))

    def test_worker_snapshot_exposes_skin_rows_not_every_bin(self):
        self.engine.source_skins = {
            0: ["root-skin0-a", "root-skin0-b"],
            2: ["root-skin2"],
        }
        self.engine.source_bins = {
            "root-skin0-a": False,
            "root-skin0-b": False,
            "root-skin2": False,
            "linked-only": False,
        }
        self.engine.source_files = {
            "root-skin0-a": ("a.bin", "data/characters/a/skins/skin0.bin"),
            "root-skin0-b": ("b.bin", "data/characters/b/skins/skin0.bin"),
            "root-skin2": ("c.bin", "data/characters/c/skins/skin2.bin"),
            "linked-only": ("shared.bin", "data/shared/shared.bin"),
        }
        snapshot = bumpath_worker._source_snapshot(self.engine)
        self.assertEqual(
            snapshot["source_skins"],
            [
                ("Skin0", ("root-skin0-a", "root-skin0-b"), False),
                ("Skin2", ("root-skin2",), False),
            ],
        )
        self.assertNotIn("source_bins", snapshot)

    def _make_test_bin(self, fields):
        module = bumpath.pyRitoFile.bin
        entry = module.BINEntry(
            hash="87654321",
            type="12345678",
            data=fields,
        )
        return module.BIN(
            version=3,
            links=[],
            entries=[entry],
            patches=[],
        ).write(None, raw=True)

    def test_bumpath_fast_bin_reader_skips_width_resolver_without_hash_fields(self):
        module = bumpath.pyRitoFile.bin
        raw = self._make_test_bin([
            module.BINField(
                hash="11111111",
                type=module.BINType.STRING,
                data="assets/characters/rengar/skins/body.skn",
            ),
            module.BINField(
                hash="22222222",
                type=module.BINType.FILE,
                data="0123456789abcdef",
            ),
        ])
        with patch.object(
            module,
            "resolve_object_body_hash_widths",
            side_effect=AssertionError("narrow object should not need width inference"),
        ):
            parsed = module.BIN().read(
                raw, raw=True, skip_ambiguous_entries=True,
                fast_hash_width=True,
            )
        self.assertEqual(len(parsed.entries), 1)
        self.assertEqual(
            parsed.entries[0].data[0].data,
            "assets/characters/rengar/skins/body.skn",
        )
        self.assertEqual(
            parsed.entries[0].data[1].data,
            "0123456789abcdef",
        )

    def test_bumpath_fast_bin_reader_falls_back_for_wide_hash_fields(self):
        module = bumpath.pyRitoFile.bin
        raw = self._make_test_bin([
            module.BINField(
                hash="11111111",
                type=module.BINType.MAP,
                key_type=module.BINType.STRING,
                value_type=module.BINType.HASH,
                data={"wide-hash": "0123456789abcdef"},
            ),
        ])
        original_resolver = module.resolve_object_body_hash_widths
        with patch.object(
            module,
            "resolve_object_body_hash_widths",
            wraps=original_resolver,
        ) as resolver:
            parsed = module.BIN().read(
                raw, raw=True, skip_ambiguous_entries=True,
                fast_hash_width=True,
            )
        resolver.assert_called_once()
        self.assertEqual(
            parsed.entries[0].data[0].data["wide-hash"],
            "0123456789abcdef",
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


    def test_scan_metadata_reader_extracts_only_nested_path_values(self):
        module = bumpath.pyRitoFile.bin
        raw = self._make_test_bin([
            module.BINField(
                hash="11111111",
                type=module.BINType.STRING,
                data="assets/characters/rengar/skins/body.skn",
            ),
            module.BINField(
                hash="22222222",
                type=module.BINType.MAP,
                key_type=module.BINType.STRING,
                value_type=module.BINType.HASH,
                data={"asset": "0123456789abcdef"},
            ),
            module.BINField(
                hash="33333333",
                type=module.BINType.BOOL,
                data=True,
            ),
        ])

        metadata = module.BIN().read_scan_metadata(raw, raw=True)
        values = metadata["entries"][0]["values"]

        self.assertIn(
            ("assets/characters/rengar/skins/body.skn", module.BINType.STRING),
            values,
        )
        self.assertIn(("0123456789abcdef", module.BINType.HASH), values)
        self.assertEqual(len(values), 2)

    def test_scan_metadata_reader_preserves_linked_bin_paths(self):
        module = bumpath.pyRitoFile.bin
        raw = module.BIN(
            version=3,
            links=["data/characters/rengar/skins/skin1.bin"],
            entries=[
                module.BINEntry(
                    hash="87654321",
                    type="12345678",
                    data=[
                        module.BINField(
                            hash="11111111",
                            type=module.BINType.STRING,
                            data="data/shared/shared.bin",
                        )
                    ],
                )
            ],
            patches=[],
        ).write(None, raw=True)

        with tempfile.TemporaryDirectory() as folder:
            bin_path = os.path.join(folder, "linked.bin")
            with open(bin_path, "wb") as handle:
                handle.write(raw)
            metadata = module.BIN().read_scan_metadata(bin_path)

        self.assertEqual(
            metadata["links"],
            ["data/characters/rengar/skins/skin1.bin"],
        )
        self.assertEqual(
            metadata["entries"][0]["values"],
            [("data/shared/shared.bin", module.BINType.STRING)],
        )

    def test_scan_metadata_reader_extracts_patch_references(self):
        module = bumpath.pyRitoFile.bin
        raw = module.BIN(
            signature="PTCH",
            version=3,
            is_patch=True,
            links=[],
            entries=[],
            patches=[
                module.BINPatch(
                    hash="12345678",
                    path="patch/path",
                    type=module.BINType.STRING,
                    data="assets/characters/rengar/skins/patch.skn",
                )
            ],
        ).write(None, raw=True)

        metadata = module.BIN().read_scan_metadata(raw, raw=True)
        self.assertEqual(
            metadata["patch_values"],
            [(
                "assets/characters/rengar/skins/patch.skn",
                module.BINType.STRING,
            )],
        )

    def test_scan_returns_compact_reference_lists(self):
        self.engine.source_bins = {"root": True}
        self.engine.source_files = {
            "root": ("root.bin", "data/characters/rengar/skins/skin0.bin"),
            "asset-a": ("a.skn", "assets/characters/rengar/a.skn"),
            "asset-b": ("b.skn", "assets/characters/rengar/b.skn"),
        }
        self.engine._scan_requires_hashes = lambda selected: False
        self.engine._cached_scan_metadata = lambda key, lazy_wad_hashes=False: {
            "relative_path": self.engine.source_files[key][1],
            "links": [],
            "entries": [{
                "hash": "87654321",
                "name": "ExampleEntry",
                "references": [
                    "assets/characters/rengar/a.skn",
                    "assets/characters/rengar/b.skn",
                    "assets/characters/rengar/a.skn",
                ],
            }],
        }
        self.engine._source_key = lambda path: {
            "assets/characters/rengar/a.skn": "asset-a",
            "assets/characters/rengar/b.skn": "asset-b",
        }.get(path)

        tree = self.engine.scan(selected_bins=["root"])

        self.assertEqual(
            tree["87654321"],
            [
                (True, "assets/characters/rengar/a.skn"),
                (True, "assets/characters/rengar/b.skn"),
            ],
        )
        self.assertEqual(
            tree["All_BINs"],
            [(True, "data/characters/rengar/skins/skin0.bin")],
        )

    def test_lazy_wad_hash_loading_occurs_only_once_per_scan_cache(self):
        cache = {}
        raw_hash = "0123456789abcdef"
        with patch.object(
            bumpath.hash_helper.Storage,
            "read_wad_hashes",
        ) as read_wad:
            first = bumpath._resolve_hashed_path(
                raw_hash,
                bumpath.BINType.FILE,
                {},
                {},
                cache,
                lazy_wad_hashes=True,
            )
            second = bumpath._resolve_hashed_path(
                raw_hash,
                bumpath.BINType.FILE,
                {},
                {},
                cache,
                lazy_wad_hashes=True,
            )

        self.assertIsNone(first)
        self.assertIsNone(second)
        read_wad.assert_called_once()

    def test_background_preindex_warms_every_source_bin_and_hash_group_silently(self):
        engine = bumpath.Bum()
        engine.source_files = {
            "skin": ("skin0.bin", "data/characters/rengar/skins/skin0.bin"),
            "linked": ("shared.bin", "data/characters/rengar/old_base_ssw.bin"),
            "character": ("rengar.bin", "data/characters/rengar/rengar.bin"),
            "not-bin": ("texture.dds", "assets/characters/rengar/texture.dds"),
        }
        indexed_keys = []

        def fake_metadata(key, lazy_wad_hashes=False):
            indexed_keys.append((key, lazy_wad_hashes))
            if key == "linked":
                raise ValueError("unusual linked BIN")
            return {"relative_path": engine.source_files[key][1]}

        with (
            patch.object(engine, "_cached_scan_metadata", side_effect=fake_metadata),
            patch.object(
                bumpath.hash_helper.Storage, "read_bin_hashes"
            ) as read_bin_hashes,
            patch.object(
                bumpath.hash_helper.Storage, "read_wad_hashes"
            ) as read_wad_hashes,
            patch("builtins.print") as printed,
        ):
            count = bumpath_worker._preindex_all_bins(
                engine, bumpath_worker.hash_helper
            )

        self.assertEqual(count, 2)
        self.assertEqual(
            indexed_keys,
            [("skin", True), ("linked", True), ("character", True)],
        )
        read_bin_hashes.assert_called_once()
        read_wad_hashes.assert_called_once()
        printed.assert_not_called()
        self.assertIsNone(engine._resolved_path_cache)

    def test_background_preindex_skips_hash_load_when_source_has_no_bins(self):
        engine = bumpath.Bum()
        engine.source_files = {
            "asset": ("texture.dds", "assets/characters/rengar/texture.dds"),
        }
        with (
            patch.object(
                bumpath.hash_helper.Storage, "read_bin_hashes"
            ) as read_bin_hashes,
            patch.object(
                bumpath.hash_helper.Storage, "read_wad_hashes"
            ) as read_wad_hashes,
        ):
            count = bumpath_worker._preindex_all_bins(
                engine, bumpath_worker.hash_helper
            )

        self.assertEqual(count, 0)
        read_bin_hashes.assert_not_called()
        read_wad_hashes.assert_not_called()

if __name__ == "__main__":
    unittest.main()
