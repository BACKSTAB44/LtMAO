import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class StartupLauncherTests(unittest.TestCase):
    def test_batch_launcher_uses_repo_relative_runtime_and_gui(self):
        launcher = (ROOT / "start.bat").read_text(encoding="utf-8").lower()
        self.assertIn('set "root=%~dp0"', launcher)
        self.assertIn('cpy\\pythonw.exe', launcher)
        self.assertIn('src\\gui.py', launcher)
        self.assertIn('start "" /d "%root%" "%pythonw%" "%gui%"', launcher)
        self.assertIn("create_shortcut.vbs", launcher)

    def test_desktop_shortcut_targets_the_bundled_gui(self):
        helper = (ROOT / "src" / "create_shortcut.vbs").read_text(
            encoding="utf-8"
        ).lower()
        self.assertIn('specialfolders("desktop")', helper)
        self.assertIn('"ltmao.lnk"', helper)
        self.assertIn('"cpy\\pythonw.exe"', helper)
        self.assertIn('"src\\gui.py"', helper)
        self.assertIn("shortcut.workingdirectory = root", helper)
        self.assertIn("shortcut.save", helper)


if __name__ == "__main__":
    unittest.main()
