import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from LtMAO import wad_tool  # noqa: E402
from LtMAO.pyRitoFile.wad import WAD, WADHasher  # noqa: E402


def quiet(function, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()):
        return function(*args, **kwargs)


def tree(root):
    found = {}
    for current, _directories, files in os.walk(root):
        for name in files:
            path = os.path.join(current, name)
            with open(path, "rb") as stream:
                found[os.path.relpath(path, root).replace("\\", "/")] = stream.read()
    return found


def empty_dirs(root):
    return sorted(
        os.path.relpath(os.path.join(current, name), root).replace("\\", "/")
        for current, directories, _files in os.walk(root)
        for name in directories
        if not os.listdir(os.path.join(current, name))
    )


class WadToolTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)

    def make_source(self, files):
        source = self.root / "source"
        for relative, data in files.items():
            path = source / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        return source

    def table(self, files):
        return {"hashes.game.txt": {WADHasher.raw_to_hex(name): name for name in files}}

    def pack(self, files):
        source = self.make_source(files)
        wad_file = self.root / "test.wad.client"
        quiet(wad_tool.pack, str(source), str(wad_file))
        return wad_file

    def unpack(self, wad_file, files, name="out", **kwargs):
        out = self.root / name
        quiet(wad_tool.unpack, str(wad_file), str(out), self.table(files), **kwargs)
        return out

    def sample(self):
        return {
            "assets/a/one.bin": b"PROP" + b"1" * 400,
            "assets/a/two.bin": b"PROP" + b"2" * 400,
            "assets/b/c/three.bin": b"PROP" + b"3" * 4000,
            "top.bin": b"PROP" + b"4" * 50,
        }

    def test_roundtrip_serial_and_threaded_match(self):
        files = self.sample()
        wad_file = self.pack(files)

        serial = self.unpack(wad_file, files, "serial")
        self.assertEqual(tree(serial), files)

        with mock.patch.object(wad_tool, "THREADED_MIN_AVG_CHUNK_BYTES", 0), \
                mock.patch("os.cpu_count", return_value=4):
            threaded = self.unpack(wad_file, files, "threaded")
        self.assertEqual(tree(threaded), files)

    def test_duplicate_files_are_stored_once_and_extract_correctly(self):
        payload = b"PROP" + b"dup" * 1000
        files = {f"d/copy{i}.bin": payload for i in range(5)}
        files["d/other.bin"] = b"PROP" + b"x" * 1000
        wad_file = self.pack(files)

        wad = WAD().read(str(wad_file))
        offsets = {chunk.offset for chunk in wad.chunks if chunk.decompressed_size == len(payload)}
        self.assertEqual(len(offsets), 1)
        self.assertEqual(sum(1 for chunk in wad.chunks if chunk.duplicated), 5)
        self.assertEqual(tree(self.unpack(wad_file, files)), files)

    def test_filter_extracts_only_requested_chunks(self):
        files = self.sample()
        wad_file = self.pack(files)
        wanted = {"assets/a/one.bin"}
        extracted = tree(self.unpack(wad_file, files, filter=wanted))
        self.assertEqual(extracted, {"assets/a/one.bin": files["assets/a/one.bin"]})
        self.assertEqual(empty_dirs(self.root / "out"), [])

    def test_overlong_name_is_hashed_and_leaves_no_empty_directories(self):
        long_name = "deep/dir/" + "x" * 300 + ".bin"
        files = {"ok/keep.bin": b"PROP" + b"1" * 40, long_name: b"PROP" + b"2" * 40}
        # Pack by hash so the long name never has to exist on disk.
        source = self.root / "source"
        source.mkdir()
        for name, data in files.items():
            (source / f"{WADHasher.raw_to_hex(name)}.bin").write_bytes(data)
        wad_file = self.root / "test.wad.client"
        quiet(wad_tool.pack, str(source), str(wad_file))

        out = self.unpack(wad_file, files)
        extracted = tree(out)
        hashed = json.loads((out / "hashed_files.json").read_text(encoding="utf-8"))
        self.assertEqual(list(hashed.values()), [long_name])
        self.assertEqual(extracted["ok/keep.bin"], files["ok/keep.bin"])
        self.assertEqual(extracted[list(hashed)[0]], files[long_name])
        self.assertNotIn("deep", os.listdir(out))
        self.assertEqual(empty_dirs(out), [])

    def test_file_path_that_is_also_a_directory_falls_back_to_hashed_name(self):
        files = {"a/b": b"PROP" + b"1" * 40, "a/b/c.bin": b"PROP" + b"2" * 40}
        source = self.root / "source"
        source.mkdir()
        for name, data in files.items():
            (source / f"{WADHasher.raw_to_hex(name)}.bin").write_bytes(data)
        wad_file = self.root / "test.wad.client"
        quiet(wad_tool.pack, str(source), str(wad_file))

        out = self.unpack(wad_file, files)
        extracted = tree(out)
        self.assertEqual(extracted["a/b/c.bin"], files["a/b/c.bin"])
        hashed = json.loads((out / "hashed_files.json").read_text(encoding="utf-8"))
        self.assertEqual(list(hashed.values()), ["a/b"])
        self.assertEqual(extracted[list(hashed)[0]], files["a/b"])

    def test_pack_is_deterministic_for_same_input(self):
        files = self.sample()
        files["dup.bin"] = files["top.bin"]
        first = self.pack(files).read_bytes()
        self.setUp()
        second = self.pack(files).read_bytes()
        self.assertEqual(first, second)


if __name__ == "__main__":
    unittest.main()
