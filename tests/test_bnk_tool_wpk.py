import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

try:
    from LtMAO import bnk_tool
    from LtMAO.pyRitoFile.wpk import WPK
except ImportError as error:  # bnk_tool's audio preview requires PyAudio.
    bnk_tool = None
    WPK = None
    BNK_TOOL_IMPORT_ERROR = error
else:
    BNK_TOOL_IMPORT_ERROR = None


@unittest.skipIf(bnk_tool is None, f"bnk_tool dependencies unavailable: {BNK_TOOL_IMPORT_ERROR}")
class WPKFolderRoundTripTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
