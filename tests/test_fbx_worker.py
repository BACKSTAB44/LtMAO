import subprocess
import sys
import unittest
from pathlib import Path


class FbxWorkerIsolationTests(unittest.TestCase):
    def test_importing_worker_wrapper_does_not_load_native_fbx(self):
        source_root = Path(__file__).resolve().parents[1] / "src"
        code = (
            "import sys; "
            f"sys.path.insert(0, {str(source_root)!r}); "
            "import LtMAO.lemon3d.fbx_worker; "
            "assert 'fbx' not in sys.modules"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        self.assertEqual(
            result.returncode,
            0,
            msg=result.stdout + result.stderr,
        )


if __name__ == "__main__":
    unittest.main()
