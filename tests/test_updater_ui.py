import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from LtMAO import setting, updater
    from LtMAO.qtGUI import updater_ui
except ImportError:  # PySide6 is not installed
    updater_ui = None


class Recorder:
    def __init__(self):
        self.calls = []

    def emit(self, *args):
        self.calls.append(args)


class FakeBridge:
    def __init__(self):
        self.available = Recorder()
        self.install_hook = Recorder()
        self.message = Recorder()
        self.ask_repair = Recorder()
        self.up_to_date = Recorder()
        self.restart_now = Recorder()


@unittest.skipIf(updater_ui is None, "PySide6 is required")
class StartupCheckTests(unittest.TestCase):
    def setUp(self):
        self._saved = dict(setting.SETTINGS.__settings__)
        setting.SETTINGS.__settings__.clear()
        self.bridge = FakeBridge()
        self.title = Recorder()
        updater_ui._bridge = self.bridge
        updater_ui.qtwidgets = SimpleNamespace(
            version_bridge=SimpleNamespace(title_ready=self.title)
        )
        updater_ui._state.update(pending=None, hook_installed=False)
        self.addCleanup(self.restore)
        patches = [
            patch.object(setting, "save", lambda: None),
            patch.object(updater, "is_git_checkout", lambda root: False),
            patch.object(updater, "read_version", lambda root: "1.0"),
            patch.object(updater, "remote_branch_version", lambda *a, **k: self.remote),
            patch.object(updater_ui, "_stage", self.fake_stage),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.remote = "1.1"
        self.staged = []

    def restore(self):
        setting.SETTINGS.__settings__.clear()
        setting.SETTINGS.__settings__.update(self._saved)

    def fake_stage(self, repair):
        self.staged.append(repair)
        release = updater.Release("a" * 40, "1.1")
        updater_ui._state["pending"] = (release, "/stage")
        return release, True

    def test_defaults(self):
        self.assertTrue(updater_ui.check_enabled())     # on by default
        self.assertFalse(updater_ui.auto_enabled())     # off by default

    def test_popup_is_shown_for_a_new_version(self):
        updater_ui.startup_check()
        self.assertEqual(self.bridge.available.calls, [("1.0", "1.1")])
        self.assertEqual(self.staged, [])
        self.assertIn("1.1", self.title.calls[0][0])

    def test_no_popup_when_up_to_date(self):
        self.remote = "1.0"
        updater_ui.startup_check()
        self.assertEqual(self.bridge.available.calls, [])
        self.assertEqual(self.title.calls, [])

    def test_check_disabled_does_nothing_and_never_touches_the_network(self):
        setting.set(updater_ui.KEY_CHECK, False)
        with patch.object(updater, "remote_branch_version", side_effect=AssertionError("network")):
            updater_ui.startup_check()
        self.assertEqual(self.bridge.available.calls, [])
        self.assertEqual(self.staged, [])

    def test_dont_ask_again_hides_the_popup_but_not_the_title_hint(self):
        setting.set(updater_ui.KEY_DONT_ASK, True)
        updater_ui.startup_check()
        self.assertEqual(self.bridge.available.calls, [])
        self.assertEqual(self.staged, [])
        self.assertEqual(len(self.title.calls), 1)

    def test_auto_update_stages_without_asking_and_installs_on_exit(self):
        setting.set(updater_ui.KEY_AUTO, True)
        updater_ui.startup_check()
        self.assertEqual(self.bridge.available.calls, [])
        self.assertEqual(self.staged, [False])
        self.assertEqual(len(self.bridge.install_hook.calls), 1)
        self.assertTrue(updater_ui.update_pending())

    def test_auto_update_works_even_after_dont_ask_again(self):
        setting.set(updater_ui.KEY_DONT_ASK, True)
        setting.set(updater_ui.KEY_AUTO, True)
        updater_ui.startup_check()
        self.assertEqual(self.staged, [False])

    def test_git_checkout_is_skipped(self):
        with patch.object(updater, "is_git_checkout", lambda root: True):
            updater_ui.startup_check()
        self.assertEqual(self.bridge.available.calls, [])

    def test_network_failure_is_quiet(self):
        with patch.object(updater, "remote_branch_version", side_effect=OSError("offline")):
            updater_ui.startup_check()
        self.assertEqual(self.bridge.available.calls, [])

    def test_re_enabling_checks_clears_dont_ask_again(self):
        setting.set(updater_ui.KEY_CHECK, False)
        setting.set(updater_ui.KEY_DONT_ASK, True)
        updater_ui.set_check_enabled(True)
        self.assertTrue(updater_ui.check_enabled())
        self.assertFalse(setting.get(updater_ui.KEY_DONT_ASK, True))

    def test_manual_check_ignores_the_switches(self):
        setting.set(updater_ui.KEY_CHECK, False)
        setting.set(updater_ui.KEY_DONT_ASK, True)
        with patch.object(updater_ui.helper.SafeThread, "start",
                          lambda name, work, *a, **k: work()):
            updater_ui.manual_check()
        self.assertEqual(self.bridge.available.calls, [("1.0", "1.1")])

    def test_manual_check_offers_repair_when_up_to_date(self):
        self.remote = "1.0"
        with patch.object(updater_ui.helper.SafeThread, "start",
                          lambda name, work, *a, **k: work()):
            updater_ui.manual_check()
        self.assertEqual(len(self.bridge.ask_repair.calls), 1)

    def test_apply_pending_launches_helper_once(self):
        release = updater.Release("b" * 40, "1.1")
        updater_ui._state["pending"] = (release, "/stage")
        with patch.object(updater, "launch_apply_helper") as launch:
            self.assertTrue(updater_ui.apply_pending())
            self.assertFalse(updater_ui.apply_pending())
        launch.assert_called_once()


if __name__ == "__main__":
    unittest.main()
