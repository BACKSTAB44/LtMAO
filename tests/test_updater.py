import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from LtMAO import updater


class UpdaterPathTests(unittest.TestCase):
    def test_pref_is_always_excluded(self):
        self.assertIsNone(updater._safe_path("pref/settings.json"))
        self.assertIsNone(updater._safe_path("PREF/cache/file.bin"))

    def test_rejects_path_traversal_and_absolute_paths(self):
        for path in ("../outside.txt", "src/../../outside.txt", "/rooted.txt", "C:/outside.txt", "src//empty.txt"):
            with self.subTest(path=path):
                with self.assertRaises(updater.UpdaterError):
                    updater._safe_path(path)

    def test_file_plan_includes_additions_changes_and_deletions(self):
        old = {
            "same.py": "old-same",
            "changed.py": "old-changed",
            "removed.py": "old-removed",
            "pref/settings.json": "user-settings",
        }
        new = {
            "same.py": "old-same",
            "changed.py": "new-changed",
            "added.py": "new-added",
            "pref/settings.json": "different-user-settings",
        }
        changed, deleted = updater._file_plan(old, new)
        self.assertEqual(changed, ["added.py", "changed.py"])
        self.assertEqual(deleted, ["removed.py"])

    def test_tree_parser_rejects_truncated_tree_for_fallback(self):
        self.assertIsNone(updater._tree_files({"truncated": True, "tree": []}))

    def test_tree_parser_rejects_symlinks(self):
        with self.assertRaises(updater.UpdaterError):
            updater._tree_files({
                "truncated": False,
                "tree": [{
                    "type": "blob",
                    "path": "linked-file",
                    "mode": "120000",
                    "sha": "abc",
                }],
            })

    def test_git_blob_sha_matches_empty_blob(self):
        self.assertEqual(
            updater._blob_sha(b""),
            "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391",
        )


    def test_uses_staged_helper_when_release_adds_or_changes_it(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            staged = root / "new" / "src" / "LtMAO" / "updater_helper.ps1"
            staged.parent.mkdir(parents=True)
            staged.write_text("incoming helper", encoding="utf-8")
            selected = updater._select_helper_source(root / "new", None, True)
            self.assertEqual(selected, staged)

    def test_reuses_installed_helper_only_when_release_keeps_it_unchanged(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            staged = root / "new"
            staged.mkdir()
            installed = root / "installed-helper.ps1"
            installed.write_text("existing helper", encoding="utf-8")
            selected = updater._select_helper_source(
                staged,
                {"src/LtMAO/updater_helper.ps1": "same-blob"},
                False,
                installed_helper=installed,
            )
            self.assertEqual(selected, installed)

    def test_rejects_release_that_removes_the_updater_helper(self):
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaises(updater.UpdaterError):
                updater._select_helper_source(Path(temporary), {}, False)


class UpdaterReleaseBoundaryTests(unittest.TestCase):
    def _commit(self, sha, tree):
        return {"sha": sha, "commit": {"tree": {"sha": tree}}}

    @patch("LtMAO.updater._version")
    @patch("LtMAO.updater._json")
    def test_targets_latest_version_commit_and_maps_installed_release(self, get_json, get_version):
        get_json.return_value = [
            self._commit("release-2", "tree-2"),
            self._commit("release-1", "tree-1"),
        ]
        get_version.side_effect = {
            "release-2": "2.0",
            "release-1": "1.0",
        }.__getitem__

        release = updater.check_for_update("1.0")

        self.assertEqual(release["commit_sha"], "release-2")
        self.assertEqual(release["tree_sha"], "tree-2")
        self.assertEqual(release["base_commit_sha"], "release-1")
        self.assertEqual(release["base_tree_sha"], "tree-1")
        self.assertFalse(release["full_snapshot_fallback"])
        self.assertEqual(get_json.call_args.args[0].endswith("/commits"), True)
        self.assertEqual(get_json.call_args.args[1]["path"], "version")

    @patch("LtMAO.updater._version")
    @patch("LtMAO.updater._json")
    def test_current_release_is_not_changed_by_later_development_commits(self, get_json, get_version):
        # GitHub's commits?path=version endpoint only returns version-file commits.
        # Later commits that do not change version are therefore not release candidates.
        get_json.return_value = [
            self._commit("release-2", "tree-2"),
            self._commit("release-1", "tree-1"),
        ]
        get_version.return_value = "2.0"

        self.assertIsNone(updater.check_for_update("2.0"))
        get_json.assert_called_once()

    @patch("LtMAO.updater._version")
    @patch("LtMAO.updater._json")
    def test_uses_full_snapshot_when_installed_release_is_not_in_history(self, get_json, get_version):
        get_json.return_value = [self._commit("release-2", "tree-2")]
        get_version.return_value = "2.0"

        release = updater.check_for_update("0.5")

        self.assertTrue(release["full_snapshot_fallback"])
        self.assertIsNone(release["base_tree_sha"])


if __name__ == "__main__":
    unittest.main()
