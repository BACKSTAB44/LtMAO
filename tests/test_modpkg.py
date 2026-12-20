import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from LtMAO import modpkg


class ModpkgTests(unittest.TestCase):
    def test_pack_folder_invokes_bundled_helper(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / "project"
            folder.mkdir()
            helper = Path(directory) / "modpkg_helper.exe"
            helper.write_bytes(b"test helper")

            with (
                mock.patch.object(modpkg, "_helper_path", return_value=helper),
                mock.patch.object(
                    modpkg.subprocess,
                    "run",
                    return_value=mock.Mock(returncode=0, stdout="packed", stderr=""),
                ) as run,
            ):
                self.assertEqual(modpkg.pack_folder(folder), "packed")

            self.assertEqual(run.call_args.args[0], [str(helper), "pack", str(folder)])

    def test_unpack_modpkg_invokes_bundled_helper(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "sample.modpkg"
            archive.write_bytes(b"package")
            helper = Path(directory) / "modpkg_helper.exe"
            helper.write_bytes(b"test helper")

            with (
                mock.patch.object(modpkg, "_helper_path", return_value=helper),
                mock.patch.object(
                    modpkg.subprocess,
                    "run",
                    return_value=mock.Mock(returncode=0, stdout="unpacked", stderr=""),
                ) as run,
            ):
                self.assertEqual(modpkg.unpack_modpkg(archive), "unpacked")

            self.assertEqual(run.call_args.args[0], [str(helper), "unpack", str(archive)])

    def test_nonzero_helper_exit_is_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            helper = folder / "modpkg_helper.exe"
            helper.write_bytes(b"test helper")
            with (
                mock.patch.object(modpkg, "_helper_path", return_value=helper),
                mock.patch.object(
                    modpkg.subprocess,
                    "run",
                    return_value=mock.Mock(returncode=1, stdout="", stderr="invalid package"),
                ),
            ):
                with self.assertRaisesRegex(RuntimeError, "invalid package"):
                    modpkg._run_helper("unpack", folder / "bad.modpkg")

    def test_convert_path_routes_folder_and_modpkg(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / "project"
            folder.mkdir()
            archive = Path(directory) / "project.modpkg"
            archive.write_bytes(b"package")
            with (
                mock.patch.object(modpkg, "pack_folder", return_value="packed") as pack,
                mock.patch.object(modpkg, "unpack_modpkg", return_value="unpacked") as unpack,
            ):
                self.assertEqual(modpkg.convert_path(folder), "packed")
                self.assertEqual(modpkg.convert_path(archive), "unpacked")
            pack.assert_called_once_with(folder)
            unpack.assert_called_once_with(archive)

    def test_invalid_input_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad.txt"
            path.write_text("not a package", encoding="utf-8")
            with self.assertRaises(ValueError):
                modpkg.convert_path(path)
            with self.assertRaises(ValueError):
                modpkg.unpack_modpkg(path)


if __name__ == "__main__":
    unittest.main()
