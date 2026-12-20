import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from LtMAO import updater


class UpdaterHttpTests(unittest.TestCase):
    @patch("LtMAO.updater.requests.get")
    def test_json_forwards_cache_revalidation_headers(self, get):
        response = Mock()
        response.json.return_value = {"ok": True}
        get.return_value = response

        result = updater._json(
            "https://api.github.com/test",
            headers={
                "Cache-Control": "no-cache",
                "Pragma": "no-cache",
            },
        )

        self.assertEqual(result, {"ok": True})
        request_headers = get.call_args.kwargs["headers"]
        self.assertEqual(request_headers["Cache-Control"], "no-cache")
        self.assertEqual(request_headers["Pragma"], "no-cache")
        self.assertEqual(request_headers["Accept"], updater.HEADERS["Accept"])
        self.assertEqual(request_headers["User-Agent"], updater.HEADERS["User-Agent"])

    @patch("LtMAO.updater.requests.get")
    def test_branch_version_uses_raw_content_with_cache_busting(self, get):
        response = Mock()
        response.text = "2.0\n"
        get.return_value = response

        self.assertEqual(updater._branch_version(), "2.0")

        url = get.call_args.args[0]
        self.assertTrue(url.startswith(f"{updater.RAW}/nxt/version?"))
        self.assertIn("cache_bust=", url)
        headers = get.call_args.kwargs["headers"]
        self.assertEqual(
            headers["Cache-Control"],
            "no-cache, no-store, max-age=0",
        )
        self.assertEqual(headers["Pragma"], "no-cache")

    @patch("LtMAO.updater.requests.get")
    def test_json_converts_github_rate_limit_403(self, get):
        response = Mock()
        response.status_code = 403
        response.json.return_value = {"message": "API rate limit exceeded"}
        response.raise_for_status.side_effect = updater.requests.HTTPError(
            "403 Client Error"
        )
        get.return_value = response

        with self.assertRaises(updater.GitHubRateLimitError):
            updater._json("https://api.github.com/test")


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


    def test_incremental_plan_always_downloads_the_independent_helper(self):
        helper_path = "src/LtMAO/updater_helper.ps1"
        plan = updater._include_helper_in_plan(
            ["src/LtMAO/updater.py"],
            {helper_path: "helper-blob", "src/LtMAO/updater.py": "updater-blob"},
        )
        self.assertEqual(
            plan,
            ["src/LtMAO/updater.py", "src/LtMAO/updater_helper.ps1"],
        )

    def test_uses_only_the_staged_helper_from_the_target_release(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            staged = root / "new" / "src" / "LtMAO" / "updater_helper.ps1"
            staged.parent.mkdir(parents=True)
            staged.write_text("incoming helper", encoding="utf-8")
            selected = updater._select_helper_source(root / "new")
            self.assertEqual(selected, staged)

    def test_rejects_release_that_removes_or_omits_the_updater_helper(self):
        with self.assertRaises(updater.UpdaterError):
            updater._include_helper_in_plan(["src/LtMAO/updater.py"], {})
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaises(updater.UpdaterError):
                updater._select_helper_source(Path(temporary))


class UpdaterReleaseBoundaryTests(unittest.TestCase):
    def _commit(self, sha, tree):
        return {"sha": sha, "commit": {"tree": {"sha": tree}}}

    def _branch_ref(self, sha="branch-head"):
        return {
            "ref": "refs/heads/nxt",
            "object": {"sha": sha, "type": "commit"},
        }

    @patch("LtMAO.updater._branch_version")
    @patch("LtMAO.updater._version")
    @patch("LtMAO.updater._json")
    def test_pins_release_history_to_fresh_branch_head(
        self, get_json, get_version, get_branch_version
    ):
        get_branch_version.return_value = "2.0"
        get_json.side_effect = [
            self._branch_ref("immutable-branch-head"),
            [
                self._commit("release-2", "tree-2"),
                self._commit("release-1", "tree-1"),
            ],
        ]
        get_version.side_effect = {
            "release-2": "2.0",
            "release-1": "1.0",
        }.__getitem__

        release = updater.check_for_update("1.0")

        self.assertEqual(release["commit_sha"], "release-2")
        self.assertEqual(release["tree_sha"], "tree-2")
        self.assertEqual(release["branch_head_sha"], "immutable-branch-head")
        self.assertEqual(release["base_commit_sha"], "release-1")
        self.assertEqual(release["base_tree_sha"], "tree-1")
        self.assertFalse(release["full_snapshot_fallback"])

        branch_call, history_call = get_json.call_args_list
        self.assertTrue(
            branch_call.args[0].startswith(f"{updater.API}/git/ref/heads/nxt?")
        )
        self.assertIn("cache_bust=", branch_call.args[0])
        self.assertEqual(
            branch_call.kwargs["headers"]["Cache-Control"],
            "no-cache, no-store, max-age=0",
        )
        self.assertEqual(branch_call.kwargs["headers"]["Pragma"], "no-cache")
        self.assertEqual(history_call.args[1]["sha"], "immutable-branch-head")
        self.assertEqual(history_call.args[1]["path"], "version")

    @patch("LtMAO.updater._branch_version")
    @patch("LtMAO.updater._json")
    def test_up_to_date_check_skips_all_rest_api_calls(self, get_json, get_branch_version):
        get_branch_version.return_value = "2.0"

        self.assertIsNone(updater.check_for_update("2.0"))

        get_json.assert_not_called()

    @patch("LtMAO.updater._latest_version_commit_from_feed")
    @patch("LtMAO.updater._version")
    @patch("LtMAO.updater._json")
    @patch("LtMAO.updater._branch_version")
    def test_rate_limit_falls_back_to_exact_release_snapshot(
        self, get_branch_version, get_json, get_version, get_feed_sha
    ):
        get_branch_version.return_value = "2.0"
        get_json.side_effect = updater.GitHubRateLimitError("rate limited")
        get_feed_sha.return_value = "release-2"
        get_version.return_value = "2.0"

        release = updater.check_for_update("1.0")

        self.assertEqual(release["commit_sha"], "release-2")
        self.assertEqual(release["version"], "2.0")
        self.assertIsNone(release["tree_sha"])
        self.assertTrue(release["full_snapshot_fallback"])

    @patch("LtMAO.updater._branch_version")
    @patch("LtMAO.updater._version")
    @patch("LtMAO.updater._json")
    def test_uses_full_snapshot_when_installed_release_is_not_in_history(
        self, get_json, get_version, get_branch_version
    ):
        get_branch_version.return_value = "2.0"
        get_json.side_effect = [
            self._branch_ref("branch-head"),
            [self._commit("release-2", "tree-2")],
        ]
        get_version.return_value = "2.0"

        release = updater.check_for_update("0.5")

        self.assertTrue(release["full_snapshot_fallback"])
        self.assertIsNone(release["base_tree_sha"])
        self.assertEqual(release["branch_head_sha"], "branch-head")

    @patch("LtMAO.updater._branch_version")
    @patch("LtMAO.updater._json")
    def test_rejects_unexpected_branch_reference(self, get_json, get_branch_version):
        get_branch_version.return_value = "2.0"
        get_json.return_value = {
            "ref": "refs/heads/main",
            "object": {"sha": "wrong-branch", "type": "commit"},
        }

        with self.assertRaises(updater.UpdaterError):
            updater.check_for_update("1.0")

        get_json.assert_called_once()

    @patch("LtMAO.updater._branch_version")
    @patch("LtMAO.updater._json")
    def test_rejects_branch_reference_without_commit_sha(self, get_json, get_branch_version):
        get_branch_version.return_value = "2.0"
        get_json.return_value = {
            "ref": "refs/heads/nxt",
            "object": {"type": "tag"},
        }

        with self.assertRaises(updater.UpdaterError):
            updater.check_for_update("1.0")

        get_json.assert_called_once()


if __name__ == "__main__":
    unittest.main()
