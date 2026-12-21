import contextlib
import io
import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

try:
    from LtMAO import bnk_tool
    from LtMAO.pyRitoFile.wpk import WPK, WPKWem
except (ImportError, OSError) as error:  # bnk_tool's audio preview requires PyAudio.
    bnk_tool = None
    WPK = None
    BNK_TOOL_IMPORT_ERROR = error
else:
    BNK_TOOL_IMPORT_ERROR = None


@unittest.skipIf(bnk_tool is None, f"bnk_tool dependencies unavailable: {BNK_TOOL_IMPORT_ERROR}")
class WPKFolderRoundTripTests(unittest.TestCase):
    def test_inspector_save_as_preserves_imported_version_and_layout(self):
        payloads = {
            501: b"first cached WEM payload",
            202: b"second cached WEM payload with a different length",
        }
        wems = [WPKWem(id=501), WPKWem(id=202)]

        with tempfile.TemporaryDirectory() as temp_dir:
            cache_dir = Path(temp_dir) / "cache"
            cache_dir.mkdir()
            output = Path(temp_dir) / "saved.wpk"

            for wem_id, payload in payloads.items():
                (cache_dir / f"{wem_id}.wem").write_bytes(payload)

            inspector = object.__new__(bnk_tool.Inspector)
            inspector.is_bnk = False
            inspector.audio = WPK(signature="r3d2", version=41, wems=wems)
            inspector.wems = wems
            inspector.get_cache_wem_file = (
                lambda wem_id: str(cache_dir / f"{wem_id}.wem")
            )

            inspector.pack(str(output))

            parsed = WPK().read(str(output))
            self.assertEqual(parsed.version, 41)
            self.assertEqual([wem.id for wem in parsed.wems], [501, 202])
            self.assertTrue(all(wem.offset % 8 == 0 for wem in parsed.wems))

            raw = output.read_bytes()
            self.assertEqual(
                [raw[wem.offset:wem.offset + wem.size] for wem in parsed.wems],
                [payloads[501], payloads[202]],
            )

    def test_unpack_pack_preserves_wpk_version_order_and_wems(self):
        payloads = {
            900: b"first source payload",
            100: b"second source payload with a different size",
        }

        class FakeInspector:
            is_bnk = False
            audio = SimpleNamespace(signature="r3d2", version=29)
            wems = [
                SimpleNamespace(id=900),
                SimpleNamespace(id=100),
            ]

            def __init__(self, *args, **kwargs):
                pass

            def extract(self, output_dir, convert_wavs=False):
                Path(output_dir).mkdir(parents=True, exist_ok=True)
                for wem_id, payload in payloads.items():
                    (Path(output_dir) / f"{wem_id}.wem").write_bytes(payload)

        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir) / "unpacked"
            output = Path(temp_dir) / "roundtrip.wpk"

            with mock.patch.object(bnk_tool, "Inspector", FakeInspector):
                with contextlib.redirect_stdout(io.StringIO()):
                    bnk_tool.bnk2dir("source.wpk", str(folder))
                    bnk_tool.dir2bnk(str(folder), str(output), False)

            metadata = json.loads(
                (folder / ".wpk_metadata.json").read_text(encoding="utf-8")
            )
            self.assertEqual(metadata["version"], 29)
            self.assertEqual(metadata["wem_ids"], [900, 100])

            parsed = WPK().read(str(output))
            self.assertEqual(parsed.version, 29)
            self.assertEqual([wem.id for wem in parsed.wems], [900, 100])

            raw = output.read_bytes()
            self.assertEqual(
                [raw[wem.offset:wem.offset + wem.size] for wem in parsed.wems],
                [payloads[900], payloads[100]],
            )



@unittest.skipIf(bnk_tool is None, f"bnk_tool dependencies unavailable: {BNK_TOOL_IMPORT_ERROR}")
class BNKCacheCleanupTests(unittest.TestCase):
    def test_cleanup_stops_audio_and_removes_cache(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            cache_dir = Path(temp_dir) / "bnk_tool"
            cache_dir.mkdir()
            (cache_dir / "12345.wem").write_bytes(b"cached WEM")
            stop = mock.Mock()
            terminate = mock.Mock()
            inspector = SimpleNamespace(
                stop=stop,
                port=SimpleNamespace(terminate=terminate),
            )

            with mock.patch.object(bnk_tool.Inspector, "cache_dir", str(cache_dir)):
                bnk_tool.Inspector.cleanup(inspector)

            stop.assert_called_once_with()
            terminate.assert_called_once_with()
            self.assertFalse(cache_dir.exists())

    def test_cleanup_removes_stale_cache_without_loaded_inspector(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            cache_dir = Path(temp_dir) / "bnk_tool"
            cache_dir.mkdir()
            (cache_dir / "orphan.wem").write_bytes(b"stale WEM")

            with mock.patch.object(bnk_tool.Inspector, "cache_dir", str(cache_dir)):
                bnk_tool.Inspector.cleanup()

            self.assertFalse(cache_dir.exists())


@unittest.skipIf(bnk_tool is None, f"bnk_tool dependencies unavailable: {BNK_TOOL_IMPORT_ERROR}")
class BNKFolderRoundTripTests(unittest.TestCase):
    def test_dir2bnk_restores_original_bkhd_chunk(self):
        unknown_bkhd_data = b"\\x10\\x20\\x30\\x40"
        original_bkhd = (
            b"BKHD"
            + struct.pack("<III", 8 + len(unknown_bkhd_data), 88, 0x12345678)
            + unknown_bkhd_data
        )
        wem_payload = b"test WEM payload"

        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir) / "unpacked"
            folder.mkdir()
            output = Path(temp_dir) / "roundtrip.bnk"
            (folder / ".bkhd").write_bytes(original_bkhd)
            (folder / "12345.wem").write_bytes(wem_payload)

            with contextlib.redirect_stdout(io.StringIO()):
                bnk_tool.dir2bnk(str(folder), str(output), True)

            self.assertEqual(
                bnk_tool.BankHelper.get_bkhd_chunk(str(output)),
                original_bkhd,
            )

            parsed = bnk_tool.pyRitoFile.bnk.BNK().read(str(output))
            self.assertEqual(parsed.bkhd.version, 88)
            self.assertEqual(parsed.bkhd.id, 0x12345678)
            self.assertEqual([wem.id for wem in parsed.didx.wems], [12345])


if __name__ == "__main__":
    unittest.main()
