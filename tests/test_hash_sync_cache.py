import hashlib
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from LtMAO.hash_helper import ALL_HASHES, CDTBHashes  # noqa: E402


class CDTBHashSyncCacheTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)

        self.original_local_dir = CDTBHashes.local_dir
        self.original_etag_path = CDTBHashes.etag_path
        self.original_marker_path = CDTBHashes.sync_marker_path
        self.original_etags = CDTBHashes.ETAG

        CDTBHashes.local_dir = self.temp_dir.name
        CDTBHashes.etag_path = os.path.join(self.temp_dir.name, "etag.json")
        CDTBHashes.sync_marker_path = os.path.join(
            self.temp_dir.name, ".sync-complete"
        )
        CDTBHashes.ETAG = {}

        for filename in ALL_HASHES:
            Path(CDTBHashes.local_file(filename)).write_text(
                "cached data\n", encoding="utf-8"
            )

    def tearDown(self):
        CDTBHashes.local_dir = self.original_local_dir
        CDTBHashes.etag_path = self.original_etag_path
        CDTBHashes.sync_marker_path = self.original_marker_path
        CDTBHashes.ETAG = self.original_etags

    def write_valid_cache(self):
        etags = {
            filename: f'"etag-{filename}"'
            for filename in ALL_HASHES
        }
        etag_bytes = json.dumps(
            etags, indent=4, ensure_ascii=False
        ).encode("utf-8")
        Path(CDTBHashes.etag_path).write_bytes(etag_bytes)

        marker = {
            "synced_at": time.time(),
            "etag_sha256": hashlib.sha256(etag_bytes).hexdigest(),
            "txt_files": CDTBHashes.local_txt_signatures(),
        }
        Path(CDTBHashes.sync_marker_path).write_text(
            json.dumps(marker), encoding="ascii"
        )

    def assert_sync_called(self, sync_hashes):
        sync_hashes.assert_called_once_with(
            *ALL_HASHES, changed_files=[]
        )

    def test_recent_successful_sync_skips_network_requests(self):
        self.write_valid_cache()

        with patch.object(CDTBHashes, "sync_hashes") as sync_hashes:
            self.assertTrue(CDTBHashes.sync_all())
            sync_hashes.assert_not_called()

    def test_legacy_sync_marker_without_table_snapshot_forces_one_refresh(self):
        # Previous releases stored only a timestamp, so there is no way to
        # know whether one of the local tables was edited before this upgrade.
        legacy_etags = {
            filename: f'"legacy-{filename}"'
            for filename in ALL_HASHES
        }
        Path(CDTBHashes.etag_path).write_text(
            json.dumps(legacy_etags), encoding="utf-8"
        )
        Path(CDTBHashes.sync_marker_path).write_text(
            str(time.time()), encoding="ascii"
        )

        etags_seen_by_sync = []

        def sync_hashes(*filenames, changed_files=None):
            etags_seen_by_sync.append(dict(CDTBHashes.ETAG))
            return True

        with patch.object(
            CDTBHashes, "sync_hashes", side_effect=sync_hashes
        ) as sync_mock:
            self.assertTrue(CDTBHashes.sync_all())
            self.assert_sync_called(sync_mock)

        self.assertEqual(etags_seen_by_sync, [{}])
        self.assertTrue(os.path.isfile(CDTBHashes.sync_marker_path))

    def test_partial_legacy_migration_retries_only_unverified_tables(self):
        legacy_etags = {
            filename: f'"legacy-{filename}"'
            for filename in ALL_HASHES
        }
        Path(CDTBHashes.etag_path).write_text(
            json.dumps(legacy_etags), encoding="utf-8"
        )
        Path(CDTBHashes.sync_marker_path).write_text(
            str(time.time()), encoding="ascii"
        )

        calls = []

        def sync_hashes(*filenames, changed_files=None):
            calls.append(dict(CDTBHashes.ETAG))
            if len(calls) == 1:
                # Simulate only the first table succeeding during migration.
                CDTBHashes.ETAG[ALL_HASHES[0]] = '"new-first-table-etag"'
                return False
            return True

        with patch.object(
            CDTBHashes, "sync_hashes", side_effect=sync_hashes
        ) as sync_mock:
            self.assertFalse(CDTBHashes.sync_all())
            marker = json.loads(
                Path(CDTBHashes.sync_marker_path).read_text(encoding="ascii")
            )
            self.assertEqual(marker["synced_at"], 0)
            self.assertTrue(CDTBHashes.sync_all())
            self.assertEqual(sync_mock.call_count, 2)

        self.assertEqual(calls[0], {})
        self.assertEqual(
            calls[1],
            {ALL_HASHES[0]: '"new-first-table-etag"'},
        )

    def test_manual_etag_rename_invalidates_recent_cache(self):
        self.write_valid_cache()
        etags = json.loads(Path(CDTBHashes.etag_path).read_text(encoding="utf-8"))
        etags["renamed.hashes.game.txt"] = etags.pop("hashes.game.txt")
        Path(CDTBHashes.etag_path).write_text(
            json.dumps(etags, indent=4), encoding="utf-8"
        )

        with patch.object(
            CDTBHashes, "sync_hashes", return_value=True
        ) as sync_hashes:
            self.assertTrue(CDTBHashes.sync_all())
            self.assert_sync_called(sync_hashes)

        self.assertNotIn("hashes.game.txt", CDTBHashes.ETAG)
        self.assertNotIn("renamed.hashes.game.txt", CDTBHashes.ETAG)
        self.assertEqual(
            set(CDTBHashes.ETAG),
            set(ALL_HASHES) - {"hashes.game.txt"},
        )

    def test_missing_etag_file_invalidates_recent_cache(self):
        self.write_valid_cache()
        os.remove(CDTBHashes.etag_path)

        with patch.object(
            CDTBHashes, "sync_hashes", return_value=True
        ) as sync_hashes:
            self.assertTrue(CDTBHashes.sync_all())
            self.assert_sync_called(sync_hashes)

        self.assertTrue(os.path.isfile(CDTBHashes.etag_path))

    def test_invalid_etag_json_forces_refresh_instead_of_aborting(self):
        self.write_valid_cache()
        Path(CDTBHashes.etag_path).write_text(
            "{broken json", encoding="utf-8"
        )

        with patch.object(
            CDTBHashes, "sync_hashes", return_value=True
        ) as sync_hashes:
            self.assertTrue(CDTBHashes.sync_all())
            self.assert_sync_called(sync_hashes)

        self.assertIsInstance(
            json.loads(Path(CDTBHashes.etag_path).read_text(encoding="utf-8")),
            dict,
        )

    def test_non_string_etag_value_is_ignored(self):
        self.write_valid_cache()
        etags = json.loads(Path(CDTBHashes.etag_path).read_text(encoding="utf-8"))
        etags["hashes.game.txt"] = 12345
        Path(CDTBHashes.etag_path).write_text(
            json.dumps(etags), encoding="utf-8"
        )

        etags_seen_by_sync = []

        def sync_hashes(*filenames, changed_files=None):
            etags_seen_by_sync.append(dict(CDTBHashes.ETAG))
            return True

        with patch.object(
            CDTBHashes, "sync_hashes", side_effect=sync_hashes
        ) as sync_mock:
            self.assertTrue(CDTBHashes.sync_all())
            self.assert_sync_called(sync_mock)

        self.assertEqual(
            etags_seen_by_sync,
            [{filename: value for filename, value in etags.items()
              if filename != "hashes.game.txt"}],
        )

    def test_modified_local_hash_table_is_downloaded_again(self):
        self.write_valid_cache()
        changed_filename = "hashes.game.txt"
        local_file = Path(CDTBHashes.local_file(changed_filename))
        original_stat = local_file.stat()
        local_file.write_text("edited data\n", encoding="utf-8")
        self.assertEqual(local_file.stat().st_size, original_stat.st_size)
        # Windows filesystem timestamp granularity can make two immediate
        # same-size writes appear to have identical metadata. Force a distinct
        # mtime so this test checks cache invalidation, not clock resolution.
        os.utime(
            local_file,
            ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns + 1_000_000_000),
        )

        etags_seen_by_sync = {}

        def sync_hashes(*filenames, changed_files=None):
            etags_seen_by_sync.update(CDTBHashes.ETAG)
            return True

        with patch.object(
            CDTBHashes, "sync_hashes", side_effect=sync_hashes
        ) as sync_mock:
            self.assertTrue(CDTBHashes.sync_all())
            self.assert_sync_called(sync_mock)

        # Clearing this validator forces an unconditional 200 response instead
        # of a 304 that would leave the manually edited local file untouched.
        self.assertNotIn(changed_filename, etags_seen_by_sync)
        self.assertIn("hashes.lcu.txt", etags_seen_by_sync)

    def test_modifying_any_other_local_txt_file_invalidates_cache(self):
        self.write_valid_cache()
        extra_table = Path(CDTBHashes.local_dir) / "extra-cdtb-table.txt"
        extra_table.write_text("local extra data\n", encoding="utf-8")

        with patch.object(
            CDTBHashes, "sync_hashes", return_value=True
        ) as sync_hashes:
            self.assertTrue(CDTBHashes.sync_all())
            self.assert_sync_called(sync_hashes)

    def test_unexpected_304_without_local_table_does_not_create_empty_file(self):
        filename = ALL_HASHES[0]
        local_file = Path(CDTBHashes.local_file(filename))
        local_file.unlink()

        class FakeResponse:
            status_code = 304
            headers = {}

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc_value, traceback):
                return False

            def raise_for_status(self):
                return None

            def iter_content(self, chunk_size):
                yield b""

        with patch("requests.get", return_value=FakeResponse()):
            self.assertFalse(CDTBHashes.sync_hashes(filename))

        self.assertFalse(local_file.exists())

    def test_unconditional_download_with_identical_bytes_is_not_an_update(self):
        filename = ALL_HASHES[0]
        local_file = Path(CDTBHashes.local_file(filename))
        existing_bytes = local_file.read_bytes()

        class FakeResponse:
            status_code = 200
            headers = {"ETag": '"same-content"'}

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc_value, traceback):
                return False

            def raise_for_status(self):
                return None

            def iter_content(self, chunk_size):
                yield existing_bytes

        changed_files = []
        with patch("requests.get", return_value=FakeResponse()):
            self.assertTrue(
                CDTBHashes.sync_hashes(filename, changed_files=changed_files)
            )

        self.assertEqual(changed_files, [])
        self.assertEqual(local_file.read_bytes(), existing_bytes)
        self.assertEqual(CDTBHashes.ETAG[filename], '"same-content"')

    def test_unconditional_download_with_different_bytes_is_an_update(self):
        filename = ALL_HASHES[0]
        local_file = Path(CDTBHashes.local_file(filename))
        downloaded_bytes = b"new server table content\n"

        class FakeResponse:
            status_code = 200
            headers = {"ETag": '"new-content"'}

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc_value, traceback):
                return False

            def raise_for_status(self):
                return None

            def iter_content(self, chunk_size):
                yield downloaded_bytes

        changed_files = []
        with patch("requests.get", return_value=FakeResponse()):
            self.assertTrue(
                CDTBHashes.sync_hashes(filename, changed_files=changed_files)
            )

        self.assertEqual(changed_files, [filename])
        self.assertEqual(local_file.read_bytes(), downloaded_bytes)

    def test_server_without_etag_drops_old_validator(self):
        filename = ALL_HASHES[0]
        downloaded_bytes = b"fresh table without an ETag\n"
        CDTBHashes.ETAG[filename] = '"stale-validator"'

        class FakeResponse:
            status_code = 200
            headers = {}

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc_value, traceback):
                return False

            def raise_for_status(self):
                return None

            def iter_content(self, chunk_size):
                yield downloaded_bytes

        with patch("requests.get", return_value=FakeResponse()):
            self.assertTrue(CDTBHashes.sync_hashes(filename))

        self.assertNotIn(filename, CDTBHashes.ETAG)
        self.assertEqual(
            Path(CDTBHashes.local_file(filename)).read_bytes(),
            downloaded_bytes,
        )

    def test_failed_refresh_invalidates_previous_success_cache(self):
        self.write_valid_cache()

        with patch.object(
            CDTBHashes, "sync_hashes", return_value=False
        ) as failed_sync:
            self.assertFalse(CDTBHashes.sync_all(force=True))
            self.assert_sync_called(failed_sync)

        marker = json.loads(
            Path(CDTBHashes.sync_marker_path).read_text(encoding="ascii")
        )
        self.assertEqual(marker["synced_at"], 0)

        with patch.object(
            CDTBHashes, "sync_hashes", return_value=True
        ) as retry_sync:
            self.assertTrue(CDTBHashes.sync_all())
            self.assert_sync_called(retry_sync)

    def test_force_refresh_bypasses_recent_sync_cache(self):
        self.write_valid_cache()

        with patch.object(
            CDTBHashes, "sync_hashes", return_value=True
        ) as sync_hashes:
            self.assertTrue(CDTBHashes.sync_all(force=True))
            self.assert_sync_called(sync_hashes)

        self.assertTrue(os.path.isfile(CDTBHashes.etag_path))
        self.assertTrue(os.path.isfile(CDTBHashes.sync_marker_path))

    def test_missing_table_forces_refresh_even_with_recent_marker(self):
        self.write_valid_cache()
        os.remove(CDTBHashes.local_file(ALL_HASHES[0]))

        with patch.object(
            CDTBHashes, "sync_hashes", return_value=True
        ) as sync_hashes:
            self.assertTrue(CDTBHashes.sync_all())
            self.assert_sync_called(sync_hashes)


if __name__ == "__main__":
    unittest.main()
