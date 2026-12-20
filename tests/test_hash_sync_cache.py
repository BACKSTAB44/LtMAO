import os
import sys
import tempfile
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

    def test_recent_successful_sync_skips_network_requests(self):
        Path(CDTBHashes.sync_marker_path).write_text(
            "recent", encoding="ascii"
        )

        with patch.object(CDTBHashes, "sync_hashes") as sync_hashes:
            self.assertTrue(CDTBHashes.sync_all())
            sync_hashes.assert_not_called()

    def test_force_refresh_bypasses_recent_sync_cache(self):
        Path(CDTBHashes.sync_marker_path).write_text(
            "recent", encoding="ascii"
        )

        with patch.object(CDTBHashes, "sync_hashes", return_value=True) as sync_hashes:
            self.assertTrue(CDTBHashes.sync_all(force=True))
            sync_hashes.assert_called_once_with(*ALL_HASHES)

        self.assertTrue(os.path.isfile(CDTBHashes.etag_path))
        self.assertTrue(os.path.isfile(CDTBHashes.sync_marker_path))

    def test_missing_table_forces_refresh_even_with_recent_marker(self):
        Path(CDTBHashes.sync_marker_path).write_text(
            "recent", encoding="ascii"
        )
        os.remove(CDTBHashes.local_file(ALL_HASHES[0]))

        with patch.object(CDTBHashes, "sync_hashes", return_value=True) as sync_hashes:
            self.assertTrue(CDTBHashes.sync_all())
            sync_hashes.assert_called_once_with(*ALL_HASHES)


if __name__ == "__main__":
    unittest.main()
