import contextlib
import io
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from LtMAO import sborf  # noqa: E402


class FakeReader:
    def __init__(self, value):
        self.value = value

    def read(self, _path):
        return self.value


class SborfTests(unittest.TestCase):
    def test_skin_fix_reorders_joints_influences_and_submeshes(self):
        root = SimpleNamespace(name="root", parent=-1)
        child = SimpleNamespace(name="child", parent=0)
        custom = SimpleNamespace(name="custom", parent=1)
        custom_skl = SimpleNamespace(
            joints=[root, child, custom],
            influences=[0, 2],
            write=mock.Mock(),
        )
        riot_skl = SimpleNamespace(
            joints=[
                SimpleNamespace(name="child"),
                SimpleNamespace(name="root"),
            ]
        )
        custom_skn = SimpleNamespace(
            submeshes=[
                SimpleNamespace(name="body"),
                SimpleNamespace(name="accessory"),
                SimpleNamespace(name="head"),
            ],
            write=mock.Mock(),
        )
        riot_skn = SimpleNamespace(
            submeshes=[
                SimpleNamespace(name="head"),
                SimpleNamespace(name="body"),
            ]
        )

        with (
            mock.patch.object(
                sborf.pyRitoFile.skl,
                "SKL",
                side_effect=[FakeReader(custom_skl), FakeReader(riot_skl)],
            ),
            mock.patch.object(
                sborf.pyRitoFile.skn,
                "SKN",
                side_effect=[FakeReader(custom_skn), FakeReader(riot_skn)],
            ),
        ):
            sborf.skin_fix(
                "custom.skl", "custom.skn", "riot.skl", "riot.skn",
                backup=False,
            )

        self.assertEqual(
            [joint.name for joint in custom_skl.joints],
            ["child", "root", "custom"],
        )
        self.assertEqual([root.parent, child.parent, custom.parent], [-1, 1, 0])
        self.assertEqual(custom_skl.influences, [1, 2])
        self.assertEqual(
            [part.name for part in custom_skn.submeshes],
            ["head", "body", "accessory"],
        )
        custom_skl.write.assert_called_once_with("custom.skl")
        custom_skn.write.assert_called_once_with("custom.skn")

    def test_skin_fix_without_restoring_removed_joints_logs_the_missing_name(self):
        custom_skl = SimpleNamespace(
            joints=[SimpleNamespace(name="root", parent=-1)],
            influences=[0],
            write=mock.Mock(),
        )
        riot_skl = SimpleNamespace(
            joints=[
                SimpleNamespace(name="root"),
                SimpleNamespace(name="removed_from_custom"),
            ]
        )
        custom_skn = SimpleNamespace(submeshes=[], write=mock.Mock())

        output = io.StringIO()
        with (
            mock.patch.object(
                sborf.pyRitoFile.skl,
                "SKL",
                side_effect=[FakeReader(custom_skl), FakeReader(riot_skl)],
            ),
            mock.patch.object(
                sborf.pyRitoFile.skn,
                "SKN",
                return_value=FakeReader(custom_skn),
            ),
            contextlib.redirect_stdout(output),
        ):
            sborf.skin_fix(
                "custom.skl", "custom.skn", "riot.skl",
                backup=False, dont_add_joint_back=True,
            )

        self.assertIn("Missing: removed_from_custom", output.getvalue())
        self.assertEqual([joint.name for joint in custom_skl.joints], ["root"])
        custom_skl.write.assert_called_once_with("custom.skl")

    def test_maskdata_adapt_maps_riot_weights_and_zeros_custom_joints(self):
        custom_skl = SimpleNamespace(
            joints=[
                SimpleNamespace(name="root"),
                SimpleNamespace(name="custom_only"),
            ]
        )
        riot_skl = SimpleNamespace(joints=[SimpleNamespace(name="root")])
        custom_bin = SimpleNamespace(write=mock.Mock())
        riot_bin = SimpleNamespace()
        custom_mask_map = SimpleNamespace(data={"old": "custom"})
        riot_mask_map = SimpleNamespace(data={"default": "riot"})
        set_weights = mock.Mock()

        with (
            mock.patch.object(
                sborf.pyRitoFile.skl,
                "SKL",
                side_effect=[FakeReader(custom_skl), FakeReader(riot_skl)],
            ),
            mock.patch.object(
                sborf.pyRitoFile.bin,
                "BIN",
                side_effect=[FakeReader(custom_bin), FakeReader(riot_bin)],
            ),
            mock.patch.object(
                sborf.mask_viewer,
                "find_mMaskDataMap",
                side_effect=[custom_mask_map, riot_mask_map],
            ),
            mock.patch.object(
                sborf.mask_viewer,
                "get_weights",
                return_value={"default": [0.75]},
            ),
            mock.patch.object(sborf.mask_viewer, "set_weights", set_weights),
        ):
            sborf.maskdata_adapt(
                "custom.skl", "custom.bin", "riot.skl", "riot.bin",
                backup=False,
            )

        self.assertEqual(custom_mask_map.data, {"default": "riot"})
        set_weights.assert_called_once_with(
            custom_bin, {"default": [0.75, 0.0]}
        )
        custom_bin.write.assert_called_once_with("custom.bin")


if __name__ == "__main__":
    unittest.main()
