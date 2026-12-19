import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from LtMAO import sco2scb


class ScoToScbTests(unittest.TestCase):
    def test_release_is_pinned_and_has_expected_digest(self):
        self.assertEqual(sco2scb.VERSION, "v1.0.2")
        self.assertIn("/v1.0.2/sco_fixer.exe", sco2scb.DOWNLOAD_URL)
        self.assertEqual(len(sco2scb.EXPECTED_SHA256), 64)

    def test_single_sco_creates_scb_and_preserves_original(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "mesh.sco"
            source.write_bytes(b"original SCO bytes")
            executable = Path(directory) / "sco_fixer.exe"

            def fake_run(args, **kwargs):
                staged_sco = Path(args[1])
                staged_sco.with_suffix(".scb").write_bytes(b"converted SCB")
                staged_sco.unlink()
                return mock.Mock(returncode=0, stdout="", stderr="")

            with (
                mock.patch.object(sco2scb, "_ensure_executable", return_value=executable),
                mock.patch.object(sco2scb.subprocess, "run", side_effect=fake_run) as run,
            ):
                message = sco2scb.convert_sco_file(source)

            self.assertEqual(source.read_bytes(), b"original SCO bytes")
            self.assertEqual(source.with_suffix(".scb").read_bytes(), b"converted SCB")
            self.assertIn("original SCO was preserved", message)
            self.assertEqual(run.call_args.kwargs["input"], "\n")

    def test_directory_converts_only_scos_and_never_touches_bins(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory)
            skin = source / "skin0"
            skin.mkdir()
            sco = skin / "mesh.sco"
            bin_file = skin / "skin0.bin"
            sco.write_bytes(b"original SCO bytes")
            original_bin_bytes = b"original BIN bytes with .sco reference"
            bin_file.write_bytes(original_bin_bytes)
            unrelated = skin / "readme.txt"
            unrelated.write_text("keep me", encoding="utf-8")
            executable = source / "sco_fixer.exe"

            def fake_run(args, **kwargs):
                staged_root = Path(args[1])
                staged_sco = staged_root / "skin0" / "mesh.sco"
                staged_bin = staged_root / "skin0" / "skin0.bin"
                self.assertTrue(staged_sco.is_file())
                self.assertFalse(staged_bin.exists())
                self.assertFalse((staged_root / "skin0" / "readme.txt").exists())

                staged_sco.with_suffix(".scb").write_bytes(b"converted SCB")
                staged_sco.unlink()

                # Even if the upstream tool unexpectedly emits a BIN, LtMAO
                # must never copy it back into the user's directory.
                staged_bin.write_bytes(b"modified BIN bytes")
                return mock.Mock(returncode=0, stdout="", stderr="")

            with (
                mock.patch.object(sco2scb, "_ensure_executable", return_value=executable),
                mock.patch.object(sco2scb.subprocess, "run", side_effect=fake_run),
            ):
                message = sco2scb.convert_directory(source)

            self.assertEqual(sco.read_bytes(), b"original SCO bytes")
            self.assertEqual(sco.with_suffix(".scb").read_bytes(), b"converted SCB")
            self.assertEqual(bin_file.read_bytes(), original_bin_bytes)
            self.assertEqual(unrelated.read_text(encoding="utf-8"), "keep me")
            self.assertIn("original .sco files were preserved", message)
            self.assertIn("BIN files were not touched", message)

    def test_directory_without_scos_does_not_download_converter(self):
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch.object(sco2scb, "_ensure_executable") as ensure:
                message = sco2scb.convert_directory(directory)
            ensure.assert_not_called()
            self.assertIn("No .sco files found", message)

    def test_scb_context_resolves_matching_sco(self):
        with tempfile.TemporaryDirectory() as directory:
            scb = Path(directory) / "mesh.scb"
            sco = scb.with_suffix(".sco")
            scb.write_bytes(b"existing SCB")
            sco.write_bytes(b"source SCO")

            with mock.patch.object(
                sco2scb, "convert_sco_file", return_value="converted"
            ) as convert:
                self.assertEqual(sco2scb.convert_path(scb), "converted")

            convert.assert_called_once_with(sco)

    def test_scb_context_without_matching_sco_is_clear(self):
        with tempfile.TemporaryDirectory() as directory:
            scb = Path(directory) / "mesh.scb"
            scb.write_bytes(b"existing SCB")
            with self.assertRaisesRegex(FileNotFoundError, "matching source SCO"):
                sco2scb.convert_path(scb)


if __name__ == "__main__":
    unittest.main()
