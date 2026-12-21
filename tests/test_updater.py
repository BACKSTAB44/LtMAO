import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from LtMAO import gitfetch, updater  # noqa: E402

GIT = shutil.which("git")


class FakeResponse:
    def __init__(self, content=b"", status=200):
        self.content = content
        self.status_code = status
        self.text = content.decode("utf-8", "replace")

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeGitHub:
    """Serves a local git repository through the two interfaces the updater
    uses (git smart-HTTP v2 and raw file URLs). Any REST API use fails the
    test, mirroring a user whose API quota is exhausted (HTTP 403)."""

    def __init__(self, repo):
        self.repo = repo
        self.requests = []
        self.tamper = {}

    def git(self, *args, input=None):
        return subprocess.run(
            ["git", "-C", self.repo, *args], input=input,
            capture_output=True, check=True,
        ).stdout

    def get(self, url, **kwargs):
        self.requests.append(url)
        if "api.github.com" in url:
            return FakeResponse(b'{"message":"API rate limit exceeded"}', 403)
        prefix = f"{updater.RAW_URL}/{updater.REPO}/"
        assert url.startswith(prefix), url
        ref, _, path = url[len(prefix):].partition("/")
        from urllib.parse import unquote
        path = unquote(path)
        if ref == updater.BRANCH:
            ref = "HEAD"
        try:
            data = self.git("show", f"{ref}:{path}")
        except subprocess.CalledProcessError:
            return FakeResponse(b"", 404)
        return FakeResponse(self.tamper.get(path, data))

    def post(self, url, data=None, headers=None, **kwargs):
        self.requests.append(url)
        assert "api.github.com" not in url
        assert headers and headers.get("Git-Protocol") == "version=2"
        lines = [p for k, p in gitfetch.iter_pkts(data) if k == "data"]
        command = lines[0].decode().strip()
        if command == "command=ls-refs":
            head = self.git("rev-parse", "HEAD").decode().strip()
            return FakeResponse(
                gitfetch.pkt(f"{head} refs/heads/{updater.BRANCH}\n".encode())
                + gitfetch.FLUSH
            )
        want = next(l.decode().split()[1] for l in lines if l.startswith(b"want "))
        depth = next(int(l.decode().split()[1]) for l in lines if l.startswith(b"deepen "))
        pack = self.pack_for(want, depth)
        body = gitfetch.pkt(b"packfile\n")
        for start in range(0, len(pack), 30000):
            body += gitfetch.pkt(b"\x01" + pack[start:start + 30000])
        return FakeResponse(body + gitfetch.FLUSH)

    def pack_for(self, want, depth):
        """Commits and trees (no file data) of the newest `depth` commits,
        like a shallow `filter blob:none` fetch."""
        commits = self.git("rev-list", f"--max-count={depth}", want).decode().split()
        revs = [want]
        total = len(self.git("rev-list", want).decode().split())
        if depth < total:
            revs.append(f"^{commits[-1]}")   # the shallow boundary and older
        return self.git(
            "pack-objects", "--stdout", "--revs", "--delta-base-offset",
            "--filter=blob:none", input=("\n".join(revs) + "\n").encode(),
        )


@unittest.skipUnless(GIT, "git is required to build test repositories")
class UpdaterEndToEndTests(unittest.TestCase):
    def setUp(self):
        base = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, base, True)
        self.repo = os.path.join(base, "remote")
        self.install = os.path.join(base, "install")
        os.makedirs(self.repo)
        self.git("init", "-q", "-b", updater.BRANCH)
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "t")
        # Windows runners set core.autocrlf=true, which makes `git archive`
        # write CRLF files; the test install must hold the exact stored bytes.
        self.git("config", "core.autocrlf", "false")
        self.git("config", "core.safecrlf", "false")

        # release 1.0
        self.write("version", "1.0\n")
        self.write("src/app.py", "print('one')\n")
        self.write("src/old_feature.py", "gone soon\n")
        self.write("res/data.bin", "x" * 5000)
        for i in range(30):
            self.write(f"res/many/f{i}.txt", f"file {i}\n" * 20)
        self.commit("1.0")
        self.release_one = self.rev()
        # commits that belong to 1.1
        self.write("src/app.py", "print('two')\n")
        self.write("src/new_feature.py", "brand new\n")
        os.remove(os.path.join(self.repo, "src", "old_feature.py"))
        self.commit("work for 1.1")
        self.write("version", "1.1\n")
        self.commit("1.1")
        self.release_two = self.rev()
        # unreleased work after the 1.1 version bump
        self.write("src/app.py", "print('unreleased')\n")
        self.write("src/unreleased.py", "not in 1.1\n")
        self.commit("work for 1.2")

        # a user installed 1.0 and has personal data in pref/
        os.makedirs(self.install)
        subprocess.run(
            f"git -C {self.repo} archive {self.release_one} | tar -x -C {self.install}",
            shell=True, check=True,
        )
        os.makedirs(os.path.join(self.install, "pref"))
        self.write_install("pref/settings.json", '{"mine": true}')
        self.write_install("my_notes.txt", "keep me")
        # 1.0 was installed by the updater, so its manifest is known
        manifest = self.git("ls-tree", "-r", "--name-only", self.release_one).decode().split()
        self.write_install("pref/update_manifest.json", json.dumps(manifest))
        self.remote = FakeGitHub(self.repo)

    # helpers
    def git(self, *args):
        return subprocess.run(
            ["git", "-C", self.repo, *args], capture_output=True, check=True
        ).stdout

    def rev(self):
        return self.git("rev-parse", "HEAD").decode().strip()

    def write(self, rel, text):
        path = os.path.join(self.repo, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", newline="") as f:
            f.write(text)

    def write_install(self, rel, text):
        path = os.path.join(self.install, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", newline="") as f:
            f.write(text)

    def commit(self, message):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)

    def snapshot(self):
        result = {}
        for root, _dirs, files in os.walk(self.install):
            if os.sep + "update_staging" in root or "update_hashcache" in root:
                continue
            for name in files:
                if name == "update_hashcache.json":
                    continue
                path = os.path.join(root, name)
                with open(path, "rb") as f:
                    result[os.path.relpath(path, self.install)] = f.read()
        return result

    # tests
    def test_release_is_the_version_commit_not_branch_head(self):
        release, tree = updater.find_release(self.remote)
        self.assertEqual(release.sha, self.release_two)
        self.assertEqual(release.version, "1.1")
        self.assertNotEqual(release.sha, self.rev())
        self.assertNotIn("src/unreleased.py", tree)
        self.assertEqual(
            tree["src/app.py"],
            self.git("rev-parse", f"{self.release_two}:src/app.py").decode().strip(),
        )

    def test_version_check_ignores_stale_cached_branch_url(self):
        # raw.githubusercontent.com caches <branch>/version for minutes after a
        # push. The check must not depend on it (regression: users were told
        # they were up to date, then offered the previous version).
        real_get = self.remote.get

        def stale_get(url, **kwargs):
            if url == f"{updater.RAW_URL}/{updater.REPO}/{updater.BRANCH}/version":
                return FakeResponse(b"0.9-stale\n")
            return real_get(url, **kwargs)

        self.remote.get = stale_get
        self.assertEqual(updater.remote_branch_version(self.remote), "1.1")

    def _drop_manifest(self):
        os.remove(os.path.join(self.install, "pref", "update_manifest.json"))

    def test_dropped_file_is_deleted_even_without_a_manifest(self):
        # Regression: a removed file stayed forever when the install had no
        # record of ever receiving it.
        self._drop_manifest()
        release, directory = updater.prepare_update(self.install, session=self.remote)
        deletes = Path(directory, "delete.txt").read_text().split()
        self.assertEqual(deletes, ["src\\old_feature.py"])

    def test_edited_dropped_file_is_kept_without_a_manifest(self):
        self._drop_manifest()
        self.write_install("src/old_feature.py", "my own changes\n")
        _release, directory = updater.prepare_update(self.install, session=self.remote)
        self.assertFalse(Path(directory, "delete.txt").exists()
                         and Path(directory, "delete.txt").read_text().strip())

    def test_user_files_are_never_deleted(self):
        self._drop_manifest()
        _release, directory = updater.prepare_update(self.install, session=self.remote)
        deletes = Path(directory, "delete.txt").read_text()
        self.assertNotIn("my_notes", deletes)
        self.assertNotIn("pref", deletes)

    def test_never_uses_the_rest_api(self):
        updater.prepare_update(self.install, session=self.remote)
        self.assertTrue(self.remote.requests)
        self.assertFalse([u for u in self.remote.requests if "api.github.com" in u])

    def test_staging_downloads_only_changed_released_files(self):
        before = self.snapshot()
        release, directory = updater.prepare_update(self.install, session=self.remote)
        self.assertEqual(release.version, "1.1")
        info = json.loads(Path(directory, "ready.json").read_text())
        self.assertEqual(
            sorted(info["files"]),
            ["src/app.py", "src/new_feature.py", "version"],
        )
        staged_app = os.path.join(directory, "files", "src", "app.py")
        self.assertEqual(Path(staged_app).read_text(), "print('two')\n")   # not 'unreleased'
        self.assertFalse(os.path.exists(os.path.join(directory, "files", "src", "unreleased.py")))
        self.assertEqual(Path(directory, "version.new").read_text(), "1.1\n")
        # the live installation, including pref/, is untouched while staging
        self.assertEqual(self.snapshot(), before)
        # files the new release dropped are scheduled for removal
        self.assertEqual(
            Path(directory, "delete.txt").read_text().split(),
            ["src\\old_feature.py"],
        )
        self.assertEqual(updater.find_ready_update(self.install)[0].sha, self.release_two)

    def test_up_to_date_install_downloads_nothing(self):
        self.write_install("version", "1.1\n")
        subprocess.run(
            f"git -C {self.repo} archive {self.release_two} | tar -x -C {self.install}",
            shell=True, check=True,
        )
        release, directory = updater.prepare_update(self.install, session=self.remote)
        self.assertIsNone(directory)
        self.assertEqual(release.version, "1.1")

    def test_repair_redownloads_damaged_file(self):
        subprocess.run(
            f"git -C {self.repo} archive {self.release_two} | tar -x -C {self.install}",
            shell=True, check=True,
        )
        self.write_install("res/many/f3.txt", "damaged")
        _, directory = updater.prepare_update(self.install, repair=True, session=self.remote)
        info = json.loads(Path(directory, "ready.json").read_text())
        self.assertEqual(list(info["files"]), ["res/many/f3.txt"])

    def test_tampered_download_is_rejected_and_nothing_changes(self):
        self.remote.tamper["src/app.py"] = b"print('evil')\n"
        before = self.snapshot()
        with patch.object(updater.time, "sleep", lambda s: None):
            with self.assertRaises(updater.UpdateError):
                updater.prepare_update(self.install, session=self.remote)
        self.assertEqual(self.snapshot(), before)
        self.assertIsNone(updater.find_ready_update(self.install))

    def test_git_checkout_is_never_updated(self):
        os.makedirs(os.path.join(self.install, ".git"))
        with self.assertRaises(updater.UpdateError):
            updater.prepare_update(self.install, session=self.remote)
        self.assertEqual(self.remote.requests, [])

    def test_history_deeper_than_first_request(self):
        for i in range(70):
            self.write("src/unreleased.py", f"{i}\n")
            self.commit(f"more work {i}")
        release, _ = updater.find_release(self.remote)
        self.assertEqual(release.sha, self.release_two)


class PackParsingTests(unittest.TestCase):
    @unittest.skipUnless(GIT, "git is required")
    def test_parses_real_pack_with_deltas(self):
        with tempfile.TemporaryDirectory() as repo:
            def git(*args, input=None):
                return subprocess.run(
                    ["git", "-C", repo, *args], input=input,
                    capture_output=True, check=True,
                ).stdout
            git("init", "-q")
            git("config", "user.email", "t@example.com")
            git("config", "user.name", "t")
            for n in range(5):
                for i in range(40):
                    with open(os.path.join(repo, f"file{i}.txt"), "w") as f:
                        f.write(f"line {i}\n" * 50 + f"rev {n}\n")
                git("add", "-A")
                git("commit", "-q", "-m", f"c{n}")
            head = git("rev-parse", "HEAD").decode().strip()
            pack = git("pack-objects", "--stdout", "--revs", "--delta-base-offset",
                       input=f"{head}\n".encode())
            objects = gitfetch.parse_pack(pack)
            listed = git("rev-list", "--objects", head).decode().split("\n")
            for line in listed:
                if line.strip():
                    self.assertIn(line.split()[0], objects)
            tree_sha, parents = gitfetch.parse_commit(objects[head][1])
            self.assertEqual(len(parents), 1)
            names = [name for _m, name, _s in gitfetch.parse_tree(objects[tree_sha][1])]
            self.assertIn("file7.txt", names)

    def test_rejects_corrupt_pack(self):
        with self.assertRaises(gitfetch.GitProtocolError):
            gitfetch.parse_pack(b"PACK" + b"\0" * 40)
        with self.assertRaises(gitfetch.GitProtocolError):
            gitfetch.parse_pack(b"nope")


class HelperScriptTests(unittest.TestCase):
    def test_script_waits_copies_then_writes_version_last(self):
        script = updater.build_helper_script(
            r"C:\Users\Win 10\LtMAO (x)\50%", r"C:\Users\Win 10\LtMAO\pref\update_staging\abc", 1234, "1.1"
        )
        self.assertIn('set "PID=1234"', script)
        self.assertIn("50%%", script)               # '%' escaped for batch
        self.assertLess(script.index(":wait"), script.index("robocopy"))
        self.assertLess(script.index("robocopy"), script.index('"%ROOT%\\version"'))
        self.assertLess(script.index("goto fail"), script.index('"%ROOT%\\version"'))
        self.assertIn("update_manifest.json", script)
        self.assertNotIn("pref\\settings", script)  # never touches user settings
        self.assertTrue(script.endswith("\r\n"))


class PathSafetyTests(unittest.TestCase):
    def test_path_validation(self):
        valid = updater.is_valid_repo_path
        self.assertTrue(valid("src/LtMAO/updater.py"))
        for bad in ("", "/abs", "a/../b", "a//b", "a\\b", "C:/x", "a/b/", "x.", "a:b", "a/..", "a/*"):
            self.assertFalse(valid(bad), bad)
        self.assertTrue(updater.is_ignored("pref/settings.json"))
        self.assertTrue(updater.is_ignored(".github/workflows/x.yml"))
        self.assertFalse(updater.is_ignored("src/x.py"))

    def test_blob_hash_matches_git(self):
        with tempfile.NamedTemporaryFile(delete=False) as f:
            f.write(b"hello\n")
        self.addCleanup(os.remove, f.name)
        self.assertEqual(updater.git_blob_sha1(f.name), "ce013625030ba8dba906f756967f9e9ca394464a")
        self.assertEqual(updater.bytes_blob_sha1(b"hello\n"), "ce013625030ba8dba906f756967f9e9ca394464a")


if __name__ == "__main__":
    unittest.main()
