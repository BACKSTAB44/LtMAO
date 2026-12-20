import unittest

from LtMAO import bumpath


class TestBumpath(unittest.TestCase):
    def test_bum_path_inserts_prefix_after_first_path_component(self):
        self.assertEqual(
            bumpath.bum_path("characters/rengar/skins/base/skin0.bin", "bum"),
            "characters/bum/rengar/skins/base/skin0.bin",
        )

    def test_bum_path_handles_single_component_paths(self):
        self.assertEqual(bumpath.bum_path("effects.bin", "bum"), "bum/effects.bin")

    def test_is_character_bin_identifies_character_bin_paths(self):
        self.assertTrue(bumpath.is_character_bin("assets/characters/rengar/rengar.bin"))
        self.assertFalse(
            bumpath.is_character_bin("assets/characters/rengar/skins/base/skin0.bin")
        )
        self.assertFalse(bumpath.is_character_bin("assets/characters/khazix/khazix.bin"))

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
