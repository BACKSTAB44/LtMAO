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
        }
        Path(CDTBHashes.sync_marker_path).write_text(
            json.dumps(marker), encoding="ascii"
        )

    def test_recent_successful_sync_skips_network_requests(self):
        self.write_valid_cache()

        with patch.object(CDTBHashes, "sync_hashes") as sync_hashes:
            self.assertTrue(CDTBHashes.sync_all())
            sync_hashes.assert_not_called()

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
            sync_hashes.assert_called_once_with(
                *ALL_HASHES, changed_files=[]
            )

        self.assertEqual(CDTBHashes.ETAG, etags)

    def test_missing_etag_file_invalidates_recent_cache(self):
        self.write_valid_cache()
        os.remove(CDTBHashes.etag_path)

        with patch.object(
            CDTBHashes, "sync_hashes", return_value=True
        ) as sync_hashes:
            self.assertTrue(CDTBHashes.sync_all())
            sync_hashes.assert_called_once_with(
                *ALL_HASHES, changed_files=[]
            )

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
            sync_hashes.assert_called_once_with(
                *ALL_HASHES, changed_files=[]
            )

        self.assertIsInstance(
            json.loads(Path(CDTBHashes.etag_path).read_text(encoding="utf-8")),
            dict,
        )

    def test_force_refresh_bypasses_recent_sync_cache(self):
        self.write_valid_cache()

        with patch.object(
            CDTBHashes, "sync_hashes", return_value=True
        ) as sync_hashes:
            self.assertTrue(CDTBHashes.sync_all(force=True))
            sync_hashes.assert_called_once_with(
                *ALL_HASHES, changed_files=[]
            )

        self.assertTrue(os.path.isfile(CDTBHashes.etag_path))
        self.assertTrue(os.path.isfile(CDTBHashes.sync_marker_path))

    def test_missing_table_forces_refresh_even_with_recent_marker(self):
        self.write_valid_cache()
        os.remove(CDTBHashes.local_file(ALL_HASHES[0]))

        with patch.object(
            CDTBHashes, "sync_hashes", return_value=True
        ) as sync_hashes:
            self.assertTrue(CDTBHashes.sync_all())
            sync_hashes.assert_called_once_with(
                *ALL_HASHES, changed_files=[]
            )


if __name__ == "__main__":
    unittest.main()
