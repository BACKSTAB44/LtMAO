import hashlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from LtMAO import tex_thumbnail_provider


class TexThumbnailProviderTests(unittest.TestCase):
    def test_release_is_pinned_to_v1_1_0(self):
        self.assertEqual(tex_thumbnail_provider.VERSION, "v1.1.0")
        self.assertIn("/v1.1.0/TexThumbnailProvider.dll", tex_thumbnail_provider.DOWNLOAD_URL)
        self.assertEqual(len(tex_thumbnail_provider.EXPECTED_SHA256), 64)

    def test_sha256_verification_accepts_matching_file(self):
        payload = b"test DLL payload"
        expected = hashlib.sha256(payload).hexdigest()

        with tempfile.TemporaryDirectory() as directory:
            dll_path = Path(directory) / "provider.dll"
            dll_path.write_bytes(payload)

            self.assertEqual(
                tex_thumbnail_provider._verify_sha256(dll_path, expected),
                expected,
            )

    def test_sha256_verification_rejects_modified_file(self):
        with tempfile.TemporaryDirectory() as directory:
            dll_path = Path(directory) / "provider.dll"
            dll_path.write_bytes(b"modified DLL payload")

            with self.assertRaisesRegex(RuntimeError, "SHA-256"):
                tex_thumbnail_provider._verify_sha256(
                    dll_path,
                    "0" * 64,
                )

    def test_disable_notifies_explorer_after_unregistering(self):
        with tempfile.TemporaryDirectory() as directory:
            install_dir = Path(directory) / "TexThumbnailProvider"
            dll_path = install_dir / "v1.1.0" / "TexThumbnailProvider.dll"
            dll_path.parent.mkdir(parents=True)
            dll_path.write_bytes(b"test DLL")

            with (
                mock.patch.object(tex_thumbnail_provider, "_require_supported_windows"),
                mock.patch.object(tex_thumbnail_provider, "_install_directory", return_value=install_dir),
                mock.patch.object(tex_thumbnail_provider, "_registered_dll_path", return_value=dll_path),
                mock.patch.object(tex_thumbnail_provider, "_is_inside_install_directory", return_value=True),
                mock.patch.object(tex_thumbnail_provider, "_run_regsvr32") as unregister,
                mock.patch.object(tex_thumbnail_provider, "_notify_shell_association_changed", return_value=True) as notify,
                mock.patch.object(tex_thumbnail_provider, "is_enabled", return_value=False),
            ):
                message = tex_thumbnail_provider.disable()

            unregister.assert_called_once_with(True, dll_path)
            notify.assert_called_once_with()
            self.assertIn("Explorer was notified", message)

    def test_status_is_false_outside_windows(self):
        if sys.platform == "win32":
            self.skipTest("This test checks the non-Windows fallback.")
        self.assertFalse(tex_thumbnail_provider.is_enabled())


if __name__ == "__main__":
    unittest.main()
