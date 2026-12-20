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

    def test_native_overlay_adapts_plain_paths_without_modifying_files_txt(self):
        with tempfile.TemporaryDirectory() as temporary:
            temp_root = Path(temporary)
            mod_root = temp_root / "ExampleMod"
            bin_path = mod_root / "data" / "characters" / "Rengar" / "skin0.bin"
            bin_path.parent.mkdir(parents=True)
            files_txt = mod_root / "files.txt"
            original_files_txt = "assets/file1.anm\\nassets/file2.anm\\n"
            files_txt.write_text(original_files_txt, encoding="utf-8")

            custom_dir = temp_root / "custom_hashes"
            custom_dir.mkdir()
            custom_table = custom_dir / "hashes.game.txt"
            custom_table.write_text(
                "0123456789abcdef known/custom/path.anm\\n",
                encoding="utf-8",
            )

            overlay = RITOBIN._prepare_native_files_txt_overlay(
                str(temp_root / "scratch"),
                [str(bin_path)],
                str(custom_dir),
            )

            self.assertIsNotNone(overlay)
            overlay_table = Path(overlay) / "hashes.game.txt"
            rows = overlay_table.read_text(encoding="utf-8").splitlines()
            self.assertIn("0123456789abcdef known/custom/path.anm", rows)
            self.assertIn(
                f"{WADHasher.raw_to_hex('assets/file1.anm')} assets/file1.anm",
                rows,
            )
            self.assertIn(
                f"{WADHasher.raw_to_hex('assets/file2.anm')} assets/file2.anm",
                rows,
            )
            self.assertEqual(files_txt.read_text(encoding="utf-8"), original_files_txt)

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
