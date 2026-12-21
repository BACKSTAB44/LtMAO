import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from LtMAO import hash_helper, wad_tool
from LtMAO.hash_helper import CDTBHashes, CustomHashes, ExtractedHashes, Storage
from LtMAO.pyRitoFile.bin import BIN, BINEntry, BINField, BINType


def make_bin(index):
    vfx = Storage.bin_hashes['VfxSystemDefinitionData']
    particle_path = Storage.bin_hashes['particlePath']
    entries = [
        BINEntry(
            hash=f'{index:08x}',
            type=vfx,
            data=[
                BINField(hash=particle_path, type=BINType.STRING, data=f'Particles/Test{index}'),
                BINField(hash='11111111', type=BINType.STRING,
                         data=f'assets/characters/test{index}/skins/base/tex{index}.dds'),
            ],
        ),
        BINEntry(
            hash=f'{index + 1000:08x}',
            type='87654321',
            data=[
                BINField(hash='22222222', type=BINType.STRING,
                         data=f'data/characters/test{index}/skins/base/other{index}.bin'),
            ],
        ),
    ]
    return BIN(
        signature='PROP', version=3, is_patch=False,
        links=[f'data/linked/link{index}.bin'], entries=entries, patches=[],
    ).write(None, raw=True)


class ExtractionProcessTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        raw = Path(self.tmp) / 'raw'
        for index in range(100):
            directory = raw / 'data' / 'bins'
            directory.mkdir(parents=True, exist_ok=True)
            (directory / f'file{index}.bin').write_bytes(make_bin(index))
        (raw / 'assets').mkdir()
        (raw / 'assets' / 'readme.txt').write_bytes(b'not a bin')
        self.wad = os.path.join(self.tmp, 'test.wad.client')
        with patch('builtins.print'):
            wad_tool.pack(str(raw), self.wad)
        self.raw = raw

    def run_extract(self, name, inputs, force_processes):
        base = os.path.join(self.tmp, name)
        saved = {}
        for cls in (CDTBHashes, ExtractedHashes, CustomHashes):
            saved[cls] = cls.local_dir
            cls.local_dir = os.path.join(base, cls.__name__)
            os.makedirs(cls.local_dir, exist_ok=True)
            self.addCleanup(setattr, cls, 'local_dir', saved[cls])
        patches = [patch('builtins.print')]
        if force_processes:
            patches += [
                patch.object(hash_helper, 'PROCESS_MIN_BYTES', 0),
                patch.object(hash_helper, '_process_worker_count', lambda n: min(2, n)),
            ]
        for p in patches:
            p.start()
        try:
            ExtractedHashes.extract(*inputs)
        finally:
            for p in reversed(patches):
                p.stop()
        result = {}
        for filename in os.listdir(ExtractedHashes.local_dir):
            with open(os.path.join(ExtractedHashes.local_dir, filename), 'rb') as f:
                result[filename] = f.read()
        return result

    def test_wad_extraction_same_with_processes(self):
        sequential = self.run_extract('seq', [self.wad], False)
        parallel = self.run_extract('par', [self.wad], True)
        self.assertTrue(sequential['hashes.game.txt'])
        self.assertTrue(sequential['hashes.binentries.txt'])
        self.assertEqual(sequential, parallel)

    def test_direct_bin_extraction_same_with_processes(self):
        files = sorted(str(p) for p in (self.raw / 'data' / 'bins').glob('*.bin'))
        sequential = self.run_extract('dseq', files, False)
        parallel = self.run_extract('dpar', files, True)
        self.assertTrue(sequential['hashes.game.txt'])
        self.assertEqual(sequential, parallel)

    def test_fresh_scan_replaces_stale_extracted_entry_and_keeps_unseen_rows(self):
        files = sorted(str(p) for p in (self.raw / 'data' / 'bins').glob('*.bin'))
        base = os.path.join(self.tmp, 'fresh-scan')
        for cls in (CDTBHashes, ExtractedHashes, CustomHashes):
            saved = cls.local_dir
            cls.local_dir = os.path.join(base, cls.__name__)
            os.makedirs(cls.local_dir, exist_ok=True)
            self.addCleanup(setattr, cls, 'local_dir', saved)

        stale_file = ExtractedHashes.local_file('hashes.binentries.txt')
        with open(stale_file, 'w', encoding='utf-8', newline='\\n') as output:
            output.write('00000000 modelHeight\\n')
            output.write('ffffffff retained-old-entry\\n')

        with patch('builtins.print'):
            ExtractedHashes.extract(files[0])

        result = CustomHashes._read_table(stale_file, 'hashes.binentries.txt')
        self.assertEqual(result['00000000'], 'Particles/Test0')
        self.assertEqual(result['ffffffff'], 'retained-old-entry')

    def test_falls_back_when_pool_cannot_start(self):
        sequential = self.run_extract('fseq', [self.wad], False)
        with patch('concurrent.futures.ProcessPoolExecutor', side_effect=OSError('blocked')):
            fallback = self.run_extract('ffall', [self.wad], True)
        self.assertEqual(sequential, fallback)


class ReadKeysTests(unittest.TestCase):
    def test_matches_read_table_membership(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'hashes.game.txt')
            with open(path, 'wb') as f:
                f.write(
                    b'0123456789abcdef assets/a.dds\r\n'
                    b'1111111111111111 \n'            # empty value
                    b'2222222222222222\n'             # no value
                    b'3333333333333333 x\n'
                    b'\n'
                    b'44444444444444\xff4 bad/\xfeutf8\n'
                    b'5555555555555555 data/b.bin'     # no trailing newline
                )
            table = CustomHashes._read_table(path, 'hashes.game.txt')
            wanted = set(table) | {
                '1111111111111111', '2222222222222222', '9999999999999999',
            }
            self.assertEqual(
                CustomHashes._read_keys(path, 'hashes.game.txt', wanted),
                set(table) & wanted,
            )
            self.assertEqual(CustomHashes._read_keys(path, 'hashes.game.txt', set()), set())
            self.assertEqual(
                CustomHashes._read_keys(os.path.join(tmp, 'missing'), 'hashes.game.txt', wanted),
                set(),
            )


if __name__ == '__main__':
    unittest.main()
