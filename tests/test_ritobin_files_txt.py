import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from LtMAO.pyRitoFile.bin import BINHasher
from LtMAO.pyRitoFile.wad import WADHasher
from LtMAO.tools import RITOBIN


class FilesTxtBinToPyTests(unittest.TestCase):
    def test_reads_plain_path_lines_and_resolves_wide_file_hashes(self):
        with tempfile.TemporaryDirectory() as temporary:
            mod_root = Path(temporary) / "ExampleMod"
            bin_path = mod_root / "data" / "characters" / "Rengar" / "skin0.bin"
            bin_path.parent.mkdir(parents=True)
            (mod_root / "files.txt").write_text(
                "assets/file1.anm\n"
                "assets/file2.anm\n"
                "\n",
                encoding="utf-8",
            )

            mappings = RITOBIN._load_files_txt_hashes([str(bin_path)])

            first_hash = WADHasher.raw_to_hex("assets/file1.anm")
            second_hash = WADHasher.raw_to_hex("assets/file2.anm")
            self.assertEqual(len(mappings), 2)
            self.assertEqual(mappings[first_hash], "assets/file1.anm")
            self.assertEqual(mappings[second_hash], "assets/file2.anm")
            self.assertEqual(
                BINHasher.hex_to_raw(
                    {"hashes.game.txt": mappings},
                    first_hash,
                    allow_wide=True,
                ),
                "assets/file1.anm",
            )

            # files.txt is a path list, not a "<hash> <path>" table.
            prefixed_row_hash = WADHasher.raw_to_hex(
                "0x123123123 assets/file1.anm"
            )
            self.assertNotIn(prefixed_row_hash, mappings)

    def test_deduplicates_paths_across_bins_in_the_same_mod(self):
        with tempfile.TemporaryDirectory() as temporary:
            mod_root = Path(temporary) / "ExampleMod"
            first_bin = mod_root / "data" / "characters" / "A" / "skin0.bin"
            second_bin = mod_root / "data" / "characters" / "B" / "skin0.bin"
            first_bin.parent.mkdir(parents=True)
            second_bin.parent.mkdir(parents=True)
            (mod_root / "files.txt").write_text(
                "assets/shared.anm\nassets/shared.anm\n",
                encoding="utf-8",
            )

            mappings = RITOBIN._load_files_txt_hashes(
                [str(first_bin), str(second_bin)]
            )

            self.assertEqual(
                mappings,
                {
                    WADHasher.raw_to_hex("assets/shared.anm"): "assets/shared.anm"
                },
            )

    def test_skips_bins_outside_a_mod_root_or_without_files_txt(self):
        with tempfile.TemporaryDirectory() as temporary:
            loose_bin = Path(temporary) / "skin0.bin"
            loose_bin.write_bytes(b"PROP")

            self.assertEqual(
                RITOBIN._load_files_txt_hashes([str(loose_bin)]),
                {},
            )


if __name__ == "__main__":
    unittest.main()
