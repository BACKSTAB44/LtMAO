import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from LtMAO import wiwawe

try:
    from LtMAO import bnk_tool
except ImportError:  # pyaudio / audioop are not installed
    bnk_tool = None


class InCleanDirectory(unittest.TestCase):
    def setUp(self):
        self.old = os.getcwd()
        self.dir = tempfile.mkdtemp()
        os.chdir(self.dir)
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.addCleanup(os.chdir, self.old)

    def pref_entries(self):
        return sorted(os.listdir("pref")) if os.path.isdir("pref") else []


class WiwaweDirectoryTests(InCleanDirectory):
    def test_opening_the_tab_creates_nothing(self):
        wiwawe.init()
        self.assertEqual(self.pref_entries(), [])

    def test_conversion_folders_appear_when_needed_and_vanish_after(self):
        wav = Path(self.dir, "a.wav")
        wav.write_bytes(b"RIFF")
        wiwawe.copy_wav_to_input([str(wav)])
        self.assertTrue(os.path.isdir(wiwawe.input_dir))
        self.assertTrue(os.path.isdir(wiwawe.ouput_dir))
        wiwawe.reset_cache()
        self.assertEqual(self.pref_entries(), [])

    def test_reset_cache_without_any_work_is_harmless(self):
        wiwawe.reset_cache()
        self.assertEqual(self.pref_entries(), [])


@unittest.skipIf(bnk_tool is None, "pyaudio is required")
class BnkToolDirectoryTests(InCleanDirectory):
    def test_opening_the_tab_and_clearing_the_cache_create_nothing(self):
        bnk_tool.init()
        bnk_tool.Inspector.reset_cache()
        self.assertEqual(self.pref_entries(), [])

    def test_cache_folder_is_made_on_first_use(self):
        inspector = bnk_tool.Inspector.__new__(bnk_tool.Inspector)
        inspector.audio_path = "x/Test_audio.bnk"
        inspector.is_bnk = True
        folder = inspector.get_cache_dir()
        self.assertTrue(os.path.isdir(folder))


if __name__ == "__main__":
    unittest.main()
