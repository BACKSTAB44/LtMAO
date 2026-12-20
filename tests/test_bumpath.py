import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from LtMAO import bumpath  # noqa: E402


BINType = bumpath.BINType
BINField = bumpath.pyRitoFile.bin.BINField
BINPatch = bumpath.pyRitoFile.bin.BINPatch
WADHasher = bumpath.WADHasher
BINHasher = bumpath.BINHasher


class TestBumpath(unittest.TestCase):
    def test_bum_path_inserts_prefix_after_first_path_component(self):
        self.assertEqual(
            bumpath.bum_path("characters/rengar/skins/base/skin0.bin", "bum"),
            "characters/bum/rengar/skins/base/skin0.bin",
        )

    def test_bum_path_handles_single_component_paths(self):
        self.assertEqual(bumpath.bum_path("effects.bin", "bum"), "bum/effects.bin")

    def test_bum_path_is_idempotent(self):
        self.assertEqual(
            bumpath.bum_path("assets/bum/characters/rengar/a.dds", "bum"),
            "assets/bum/characters/rengar/a.dds",
        )
        self.assertEqual(
            bumpath.bum_path("assets/custom/characters/rengar/a.dds", "custom"),
            "assets/custom/characters/rengar/a.dds",
        )

    def test_bum_path_handles_empty_prefix(self):
        self.assertEqual(bumpath.bum_path("assets/characters/rengar/a.dds", ""), "assets/characters/rengar/a.dds")

    def test_is_character_bin_identifies_character_bin_paths(self):
        self.assertTrue(bumpath.is_character_bin("assets/characters/rengar/rengar.bin"))
        self.assertFalse(
            bumpath.is_character_bin("assets/characters/rengar/skins/base/skin0.bin")
        )
        self.assertFalse(
            bumpath.is_character_bin("assets/characters/khazix/skins/khazix_skin.bin")
        )

    def test_is_character_bin_handles_malformed_paths(self):
        self.assertFalse(bumpath.is_character_bin("data/characters/aatrox.bin"))
        self.assertFalse(bumpath.is_character_bin("characters/.bin"))
        self.assertFalse(bumpath.is_character_bin("characters/aatrox/aatrox.txt"))

    def test_linked_path_repath_predicate_includes_bin_files(self):
        self.assertTrue(bumpath._is_repathable_path("assets/characters/rengar/linked.bin"))
        self.assertFalse(bumpath._is_copyable_asset("assets/characters/rengar/linked.bin"))
        self.assertTrue(bumpath._is_repathable_path("data/characters/rengar/effects.bin"))

    def test_flat_list_linked_bins_returns_transitive_dependencies_once(self):
        linked_bins = {
            "root": ["a", "b"],
            "a": ["b", "c"],
            "b": ["root", "c"],
            "c": [],
        }
        self.assertEqual(
            bumpath.flat_list_linked_bins("root", linked_bins),
            ["a", "b", "c"],
        )

    def test_walk_typed_paths_finds_nested_string_and_file_refs(self):
        string_a = "assets/characters/rengar/a.dds"
        string_b = "data/characters/rengar/b.tex"
        file_path = "assets/characters/rengar/c.dds"
        file_hash = WADHasher.raw_to_hex(file_path)

        nested_list = BINField(
            type=BINType.LIST,
            value_type=BINType.STRING,
            data=[string_a, string_b],
        )
        nested_map = BINField(
            type=BINType.MAP,
            key_type=BINType.STRING,
            value_type=BINType.LIST,
            data={
                "some-key": nested_list,
            },
        )
        outer = BINField(
            type=BINType.LIST,
            value_type=BINType.MAP,
            data=[nested_map],
        )
        file_field = BINField(type=BINType.FILE, data=file_hash)
        hashtables = {
            "hashes.game.txt": {file_hash: file_path},
        }

        found = []
        bumpath._walk_field_paths(outer, hashtables, found)
        bumpath._walk_field_paths(file_field, hashtables, found)

        self.assertEqual(
            {path for path, kind in found},
            {string_a, string_b, file_path},
        )
        self.assertIn(("assets/characters/rengar/c.dds", "file"), found)

    def test_walk_typed_paths_includes_patch_values(self):
        path = "assets/characters/rengar/patch.dds"
        field = BINField(
            type=BINType.LIST,
            value_type=BINType.STRING,
            data=[path],
        )
        patch = BINPatch(type=BINType.LIST, data=field)
        bin_file = bumpath.pyRitoFile.bin.BIN(
            signature="PTCH", version=3, is_patch=True,
            links=[], entries=[], patches=[patch]
        )

        found = bumpath._collect_bin_paths(bin_file, {})
        self.assertIn((path, "string"), found)

    def test_walk_and_repath_pointer_string_values(self):
        original = "assets/characters/rengar/pointer.dds"
        nested = BINField(type=BINType.STRING, data=original)
        pointer = BINField(
            type=BINType.POINTER,
            hash_type="12345678",
            data=[nested],
        )

        found = []
        bumpath._walk_field_paths(pointer, {}, found)
        self.assertIn((original, "string"), found)

        bumpath.Bum()._repath_field(pointer, "bum", {}, {})
        self.assertEqual(
            nested.data,
            "assets/bum/characters/rengar/pointer.dds",
        )

    def test_64_bit_hash_values_are_not_treated_as_file_hashes(self):
        original = "assets/characters/rengar/value.dds"
        file_hash = WADHasher.raw_to_hex(original)
        hashtables = {"hashes.game.txt": {file_hash: original}}
        self.assertIsNone(
            bumpath._resolve_hashed_path(file_hash, BINType.HASH, hashtables)
        )

    def _audio_reference_bin(self, path):
        entry = bumpath.pyRitoFile.bin.BINEntry(
            hash=BINHasher.raw_to_hex("TestAudioEntry"),
            type=BINHasher.raw_to_hex("TestAudioClass"),
            data=[
                BINField(
                    hash=BINHasher.raw_to_hex("AudioPath"),
                    type=BINType.STRING,
                    data=path,
                )
            ],
        )
        return bumpath.pyRitoFile.bin.BIN(
            signature="PROP", version=3, is_patch=False,
            links=[], entries=[entry], patches=[]
        )

    def test_missing_bnk_and_wpk_references_are_optional(self):
        bum = bumpath.Bum()
        for extension in (".bnk", ".wpk"):
            path = (
                "ASSETS/Sounds/Wwise2016/VO/en_US/Characters/"
                f"Rengar/Skins/Base/Rengar_Base_VO_audio{extension}"
            )
            references = bum._collect_references_for_bin(
                self._audio_reference_bin(path), {}
            )
            self.assertNotIn((path, "bum"), references)
            self.assertTrue(bumpath._is_optional_audio_file(path))

    def test_present_audio_is_repathed_unless_skip_audio_is_enabled(self):
        path = (
            "ASSETS/Sounds/Wwise2016/VO/en_US/Characters/"
            "Rengar/Skins/Base/Rengar_Base_VO_audio.bnk"
        )
        bum = bumpath.Bum()
        source_key = bumpath.unify_path(path)
        bum.source_files[source_key] = ("source.bnk", path)

        references = bum._collect_references_for_bin(
            self._audio_reference_bin(path), {}
        )
        self.assertIn((path, "bum"), references)

        skipped_references = bum._collect_references_for_bin(
            self._audio_reference_bin(path), {}, skip_audio_files=True
        )
        self.assertNotIn((path, "bum"), skipped_references)

    def test_missing_bnk_string_reference_is_left_unchanged(self):
        path = "ASSETS/Sounds/Wwise2016/VO/en_US/Characters/Rengar/Base/voice.bnk"
        field = BINField(
            hash=BINHasher.raw_to_hex("AudioPath"),
            type=BINType.STRING,
            data=path,
        )
        bumpath.Bum()._repath_field(field, "bum", {}, {})
        self.assertEqual(field.data, path)

    def test_skip_audio_preserves_present_bnk_and_wpk_references(self):
        bum = bumpath.Bum()
        for extension in (".bnk", ".wpk", ".wem", ".ogg", ".wav", ".mp3"):
            path = f"ASSETS/Sounds/Wwise2016/VO/en_US/Characters/Rengar/Base/voice{extension}"
            bum.source_files[bumpath.unify_path(path)] = ("audio", path)
            field = BINField(
                hash=BINHasher.raw_to_hex("AudioPath"),
                type=BINType.STRING,
                data=path,
            )
            bum._repath_field(
                field, "bum", {}, {}, skip_audio_files=True
            )
            self.assertEqual(field.data, path)

    def test_present_bnk_is_repathed_when_audio_skip_is_disabled(self):
        path = "ASSETS/Sounds/Wwise2016/VO/en_US/Characters/Rengar/Base/voice.bnk"
        bum = bumpath.Bum()
        bum.source_files[bumpath.unify_path(path)] = ("audio", path)
        field = BINField(
            hash=BINHasher.raw_to_hex("AudioPath"),
            type=BINType.STRING,
            data=path,
        )
        bum._repath_field(field, "bum", {}, {})
        self.assertEqual(field.data, bumpath.bum_path(path, "bum"))

    def test_repath_hashed_file_updates_hash_and_files_manifest(self):
        original = "assets/characters/rengar/skin0.dds"
        old_hash = WADHasher.raw_to_hex(original)
        hashtables = {
            "hashes.game.txt": {old_hash: original},
        }
        file_hash_paths = {}

        repathed = bumpath.Bum()._repath_typed_value(
            old_hash, BINType.FILE, "bum", hashtables, file_hash_paths
        )
        expected_path = bumpath.bum_path(original, "bum")
        expected_hash = WADHasher.raw_to_hex(expected_path)

        self.assertEqual(repathed, expected_hash)
        self.assertEqual(file_hash_paths[expected_hash], expected_path)

    def test_repath_nested_list_preserves_and_rewrites_file_values(self):
        original = "assets/characters/rengar/skin0.dds"
        old_hash = WADHasher.raw_to_hex(original)
        field = BINField(
            type=BINType.LIST,
            value_type=BINType.FILE,
            data=[old_hash],
        )
        hashtables = {
            "hashes.game.txt": {old_hash: original},
        }
        file_hash_paths = {}

        bumpath.Bum()._repath_field(
            field, "bum", hashtables, file_hash_paths
        )

        expected_path = bumpath.bum_path(original, "bum")
        expected_hash = WADHasher.raw_to_hex(expected_path)
        self.assertEqual(field.data, [expected_hash])
        self.assertEqual(file_hash_paths[expected_hash], expected_path)

    def test_nested_vfx_string_rewrite_preserves_binfield_values(self):
        old_path = "assets/characters/rengar/vfx.dds"
        new_path = "assets/bum/skin0_rengar_particles/vfx.dds"
        nested = BINField(
            type=BINType.LIST,
            value_type=BINType.STRING,
            data=[old_path],
        )
        outer = BINField(
            type=BINType.LIST,
            value_type=BINType.LIST,
            data=[nested],
        )
        changed = [False]

        result = bumpath.Bum()._rewrite_string_paths(
            outer, BINType.LIST, {old_path.lower(): new_path},
            changed=changed,
        )

        self.assertIs(result, outer)
        self.assertIs(outer.data[0], nested)
        self.assertEqual(nested.data, [new_path])
        self.assertTrue(changed[0])

    def test_nested_vfx_map_key_and_option_rewrite(self):
        old_path = "assets/characters/rengar/vfx.dds"
        new_path = "assets/bum/skin0_rengar_particles/vfx.dds"
        option = BINField(
            type=BINType.OPTION,
            value_type=BINType.STRING,
            data=old_path,
        )
        map_field = BINField(
            type=BINType.MAP,
            key_type=BINType.STRING,
            value_type=BINType.OPTION,
            data={old_path: option},
        )
        changed = [False]

        bumpath.Bum()._rewrite_string_paths(
            map_field, BINType.MAP, {old_path.lower(): new_path},
            changed=changed,
        )

        self.assertIn(new_path, map_field.data)
        self.assertEqual(map_field.data[new_path].data, new_path)
        self.assertTrue(changed[0])


if __name__ == "__main__":
    unittest.main()
