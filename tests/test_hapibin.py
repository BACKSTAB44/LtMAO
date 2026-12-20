import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from LtMAO import hapiBin  # noqa: E402


class HapiBinTests(unittest.TestCase):
    def test_registers_all_five_operations(self):
        self.assertEqual(
            [name for name, _description, _command, _needs_target in hapiBin.Helper.qt_datas],
            [
                "🔗 Copy Linked List: source -> target",
                "🎨 Copy VFX colors: source -> target",
                "🖼️ Copy Loadscreen and HUD Icon path: source -> target",
                "✨ Add VFX emitters: source -> target ",
                "💠 Fix VFX Shape Property + BirthTranslation: on source",
            ],
        )
        self.assertEqual(
            [needs_target for _name, _description, _command, needs_target in hapiBin.Helper.qt_datas],
            [True, True, True, True, False],
        )

    def test_accepts_bin_files_and_folders(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            bin_path = root / "skin0.bin"
            bin_path.write_bytes(b"")
            self.assertEqual(hapiBin.Helper.check_type(str(bin_path)), "bin")
            self.assertEqual(hapiBin.Helper.check_type(str(root)), "folder")

    def test_rejects_non_bin_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "notes.txt"
            path.write_text("test", encoding="utf-8")
            with self.assertRaises(Exception):
                hapiBin.Helper.check_type(str(path))


if __name__ == "__main__":
    unittest.main()
