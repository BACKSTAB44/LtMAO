import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from LtMAO.pyRitoFile.wpk import WPK, WPKWem  # noqa: E402


class WPKRoundTripTests(unittest.TestCase):
    def test_round_trip_preserves_version_alignment_and_payloads(self):
        payloads = [
            bytes(range(31)),
            b"second wem payload" * 3,
            bytes(range(1, 64)),
            b"last",
        ]
        wems = [
            WPKWem(id=12816564),
            WPKWem(id=16075045),
            WPKWem(id=21986186),
            WPKWem(id=31667692),
        ]

        with tempfile.TemporaryDirectory() as temp_dir:
            first_path = Path(temp_dir) / "first.wpk"
            second_path = Path(temp_dir) / "second.wpk"

            WPK(signature="r3d2", version=37, wems=wems).write(
                str(first_path), payloads
            )

            raw = first_path.read_bytes()
            self.assertEqual(raw[:4], b"r3d2")
            self.assertEqual(struct.unpack_from("<I", raw, 4)[0], 37)

            wem_count = struct.unpack_from("<I", raw, 8)[0]
            metadata_offsets = struct.unpack_from(
                f"<{wem_count}I", raw, 12
            )
            self.assertTrue(all(offset % 8 == 0 for offset in metadata_offsets))

            parsed = WPK().read(str(first_path))
            self.assertEqual(parsed.version, 37)
            self.assertEqual(
                [wem.id for wem in parsed.wems],
                [12816564, 16075045, 21986186, 31667692],
            )
            self.assertTrue(all(wem.offset % 8 == 0 for wem in parsed.wems))
            self.assertEqual(
                [raw[wem.offset:wem.offset + wem.size] for wem in parsed.wems],
                payloads,
            )
            self.assertEqual(
                parsed.wems[-1].offset + parsed.wems[-1].size,
                len(raw),
            )

            parsed_payloads = [
                raw[wem.offset:wem.offset + wem.size]
                for wem in parsed.wems
            ]
            parsed.write(str(second_path), parsed_payloads)

            # An untouched import/export round-trip should reproduce the same
            # WPK layout and bytes, not just the same WEM ID/size table.
            self.assertEqual(second_path.read_bytes(), raw)


if __name__ == "__main__":
    unittest.main()
