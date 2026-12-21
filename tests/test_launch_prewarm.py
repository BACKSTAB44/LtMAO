import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from LtMAO import launch_prewarm


class LaunchPrewarmTests(unittest.TestCase):
    def setUp(self):
        launch_prewarm._thread = None
        self.addCleanup(setattr, launch_prewarm, "_thread", None)

    def test_every_listed_module_exists(self):
        src = Path(launch_prewarm.__file__).parent
        for page_id, names in launch_prewarm.PAGE_MODULES.items():
            for name in names:
                exists = (src / f"{name}.py").is_file() or (src / name).is_dir()
                self.assertTrue(exists, f"page {page_id}: missing module {name}")

    def test_unknown_page_starts_nothing(self):
        launch_prewarm.start(999)
        self.assertIsNone(launch_prewarm._thread)
        launch_prewarm.wait(0.1)  # must not raise

    def test_imports_only_the_saved_pages_modules(self):
        imported = []
        with patch.object(launch_prewarm, "import_module", imported.append):
            launch_prewarm.start(10)
            launch_prewarm.wait(5)
        self.assertEqual(imported, ["LtMAO.bnk_tool"])

    def test_failed_import_is_swallowed(self):
        def boom(name):
            raise ImportError(name)
        with patch.object(launch_prewarm, "import_module", boom):
            launch_prewarm.start(10)
            launch_prewarm.wait(5)
        self.assertFalse(launch_prewarm._thread.is_alive())

    def test_second_start_is_ignored(self):
        with patch.object(launch_prewarm, "import_module", lambda n: None):
            launch_prewarm.start(5)
            first = launch_prewarm._thread
            launch_prewarm.start(10)
            self.assertIs(launch_prewarm._thread, first)
            launch_prewarm.wait(5)


if __name__ == "__main__":
    unittest.main()
