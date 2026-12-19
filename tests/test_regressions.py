import importlib
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


class HashStorageRegressionTests(unittest.TestCase):
    def setUp(self):
        from LtMAO import hash_helper

        self.hh = hash_helper
        self.original_dirs = (
            self.hh.CDTBHashes.local_dir,
            self.hh.ExtractedHashes.local_dir,
            self.hh.CustomHashes.local_dir,
        )
        self.original_tables = self.hh.Storage.hashtables.copy()
        self.original_custom = self.hh.Storage.custom_hashtables.copy()
        self.original_signatures = self.hh.Storage._loaded_signatures.copy()
        self.temp = tempfile.TemporaryDirectory()
        base = Path(self.temp.name)
        self.hh.CDTBHashes.local_dir = str(base / 'cdtb_hashes')
        self.hh.ExtractedHashes.local_dir = str(base / 'extracted_hashes')
        self.hh.CustomHashes.local_dir = str(base / 'custom_hashes')
        for directory in (
            self.hh.CDTBHashes.local_dir,
            self.hh.ExtractedHashes.local_dir,
            self.hh.CustomHashes.local_dir,
        ):
            os.makedirs(directory, exist_ok=True)
        self.hh.Storage._loaded_signatures.clear()

    def tearDown(self):
        (
            self.hh.CDTBHashes.local_dir,
            self.hh.ExtractedHashes.local_dir,
            self.hh.CustomHashes.local_dir,
        ) = self.original_dirs
        self.hh.Storage.hashtables.clear()
        self.hh.Storage.hashtables.update(self.original_tables)
        self.hh.Storage.custom_hashtables.clear()
        self.hh.Storage.custom_hashtables.update(self.original_custom)
        self.hh.Storage._loaded_signatures.clear()
        self.hh.Storage._loaded_signatures.update(self.original_signatures)
        self.temp.cleanup()

    def _write_rows(self, path, rows):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8', newline='\n') as output:
            for key, value in rows:
                output.write(f'{key} {value}\n')

    def _read_rows(self, path):
        return self.hh.CustomHashes._read_table(path, 'hashes.game.txt')

    def test_legacy_merged_custom_rows_are_backed_up_and_filtered(self):
        filename = 'hashes.game.txt'
        cdtb = '0000000000000001'
        extracted = '0000000000000002'
        custom = '0000000000000003'

        self._write_rows(
            self.hh.CDTBHashes.local_file(filename),
            [(cdtb, 'official/path.bin')],
        )
        self._write_rows(
            self.hh.ExtractedHashes.local_file(filename),
            [(extracted, 'extracted/path.bin')],
        )
        original_custom_rows = [
            (cdtb, 'stale/official/path.bin'),
            (extracted, 'stale/extracted/path.bin'),
            (custom, 'user/path.bin'),
        ]
        custom_path = self.hh.CustomHashes.local_file(filename)
        self._write_rows(custom_path, original_custom_rows)

        self.hh.CustomHashes.read_hashes(filename)

        merged = self.hh.Storage.hashtables[filename]
        self.assertEqual(merged[cdtb], 'official/path.bin')
        self.assertEqual(merged[extracted], 'extracted/path.bin')
        self.assertEqual(merged[custom], 'user/path.bin')
        self.assertEqual(self._read_rows(custom_path), {custom: 'user/path.bin'})

        backup = custom_path + '.pre-separated.bak'
        self.assertTrue(os.path.isfile(backup))
        self.assertEqual(self._read_rows(backup), dict(original_custom_rows))
        self.assertEqual(
            self.hh.Storage.custom_hashtables[filename],
            {custom: 'user/path.bin'},
        )

    def test_write_hashes_uses_custom_editing_view_not_merged_lookup(self):
        filename = 'hashes.game.txt'
        official = '0000000000000021'
        existing_custom = '0000000000000022'
        added_custom = '0000000000000023'
        self._write_rows(
            self.hh.CDTBHashes.local_file(filename),
            [(official, 'official/path.bin')],
        )
        self._write_rows(
            self.hh.CustomHashes.local_file(filename),
            [(existing_custom, 'user/existing.bin')],
        )

        self.hh.CustomHashes.read_custom_hashes(filename)
        # The compatibility editing view is deliberately mutable.
        self.hh.Storage.hashtables[filename][added_custom] = 'user/added.bin'
        # Simulate a caller loading the merged lookup afterwards. Persisting
        # must still use the explicitly cached user-owned layer only.
        self.hh.Storage.hashtables[filename] = {
            official: 'official/path.bin',
            existing_custom: 'user/existing.bin',
            added_custom: 'user/added.bin',
        }

        self.hh.CustomHashes.write_hashes(filename)

        self.assertEqual(
            self._read_rows(self.hh.CustomHashes.local_file(filename)),
            {
                existing_custom: 'user/existing.bin',
                added_custom: 'user/added.bin',
            },
        )
        self.assertNotIn(
            official,
            self._read_rows(self.hh.CustomHashes.local_file(filename)),
        )

    def test_write_hashes_first_call_still_backs_up_legacy_file(self):
        filename = 'hashes.game.txt'
        official = '0000000000000031'
        user_hash = '0000000000000032'
        self._write_rows(
            self.hh.CDTBHashes.local_file(filename),
            [(official, 'official/path.bin')],
        )
        custom_path = self.hh.CustomHashes.local_file(filename)
        self._write_rows(
            custom_path,
            [
                (official, 'legacy/copied/row.bin'),
                (user_hash, 'user/only.bin'),
            ],
        )
        self.hh.Storage.custom_hashtables.pop(filename, None)

        self.hh.CustomHashes.write_hashes(filename)

        self.assertTrue(os.path.isfile(custom_path + '.pre-separated.bak'))
        self.assertEqual(
            self._read_rows(custom_path),
            {user_hash: 'user/only.bin'},
        )
    def test_write_hashes_persists_only_custom_layer(self):
        filename = 'hashes.game.txt'
        official = '0000000000000011'
        custom = '0000000000000012'
        self._write_rows(
            self.hh.CDTBHashes.local_file(filename),
            [(official, 'official/path.bin')],
        )
        self.hh.Storage.hashtables[filename] = {
            official: 'official/path.bin',
            custom: 'user/path.bin',
        }
        self.hh.Storage.custom_hashtables[filename] = {
            custom: 'user/path.bin',
        }

        self.hh.CustomHashes.write_hashes(filename)

        self.assertEqual(
            self._read_rows(self.hh.CustomHashes.local_file(filename)),
            {custom: 'user/path.bin'},
        )


class BinRecoveryRegressionTests(unittest.TestCase):
    def test_extraction_mode_skips_bad_record_and_keeps_later_entries(self):
        from LtMAO.pyRitoFile.bin import BIN

        bad_body = struct.pack('<IH', 0x11111111, 1)
        bad_body += struct.pack('<IB', 0x22222222, 255)  # Invalid property type.
        good_body = struct.pack('<IH', 0x33333333, 0)

        data = b'PROP'
        data += struct.pack('<III', 3, 0, 2)  # Version, link count, entry count.
        data += struct.pack('<II', 0xAAAAAAA1, 0xBBBBBBB2)
        data += struct.pack('<I', len(bad_body)) + bad_body
        data += struct.pack('<I', len(good_body)) + good_body

        with self.assertRaises(Exception):
            BIN().read(data, raw=True)

        parsed = BIN().read(data, raw=True, skip_ambiguous_entries=True)
        self.assertEqual(len(parsed.entries), 2)
        self.assertEqual(parsed.entries[0].hash, '11111111')
        self.assertEqual(parsed.entries[0].data, [])
        self.assertEqual(parsed.entries[1].hash, '33333333')
        self.assertEqual(parsed.entries[1].data, [])


class WadRedirectRegressionTests(unittest.TestCase):
    def test_satellite_chunk_is_parsed_as_redirect_not_empty_asset(self):
        from LtMAO.pyRitoFile.stream import BytesStream
        from LtMAO.pyRitoFile.wad import WADChunk, WADCompressionType

        redirect = 'assets/test/redirected.bin'
        encoded = redirect.encode('utf-8')
        payload = struct.pack('<I', len(encoded)) + encoded
        chunk = WADChunk.default(
            offset=0,
            compressed_size=len(payload),
            compression_type=WADCompressionType.Satellite,
        )

        with BytesStream.reader(payload, raw=True) as stream:
            chunk.read_data(stream)

        self.assertEqual(chunk.redirect, redirect)
        self.assertIsNone(chunk.data)

    def test_unpack_keeps_real_assets_and_records_satellite_redirects(self):
        import json
        from unittest.mock import patch

        from LtMAO import wad_tool
        from LtMAO.pyRitoFile.wad import WADCompressionType

        class FakeChunk:
            def __init__(self, name, compression_type, data=None, redirect=None):
                self.hash = name
                self.compression_type = compression_type
                self.extension = 'bin' if data is not None else None
                self.data = data
                self.redirect = redirect

            def read_data(self, stream):
                return None

            def free_data(self):
                self.data = None

        class FakeWAD:
            def __init__(self):
                self.chunks = [
                    FakeChunk(
                        'assets/normal.bin',
                        WADCompressionType.Raw,
                        data=b'asset bytes',
                    ),
                    FakeChunk(
                        'assets/redirected.bin',
                        WADCompressionType.Satellite,
                        redirect='assets/external/target.bin',
                    ),
                ]

            def read(self, path):
                return self

            def un_hash(self, hashtables):
                return None

        with tempfile.TemporaryDirectory() as directory:
            source = os.path.join(directory, 'input.wad.client')
            output = os.path.join(directory, 'unpacked')
            Path(source).write_bytes(b'wad-placeholder')

            with patch.object(wad_tool.pyRitoFile.wad, 'WAD', FakeWAD):
                wad_tool.unpack(source, output, {})

            asset_path = os.path.join(output, 'assets', 'normal.bin')
            self.assertEqual(Path(asset_path).read_bytes(), b'asset bytes')
            redirect_path = os.path.join(output, 'assets', 'redirected.bin')
            self.assertFalse(os.path.exists(redirect_path))
            with open(
                os.path.join(output, 'satellite_redirects.json'),
                'r',
                encoding='utf-8',
            ) as redirects_file:
                redirects = json.load(redirects_file)
            self.assertEqual(
                redirects,
                {'assets/redirected.bin': 'assets/external/target.bin'},
            )


@unittest.skipUnless(os.name == 'nt', 'Explorer registry is Windows-only')
class WinLTRegistryRegressionTests(unittest.TestCase):
    def test_per_user_cascading_menu_contains_command_and_legacy_mask(self):
        import winreg

        winlt = importlib.import_module('LtMAO.winLT')
        test_shell = 'LtMAO.Tests\\shell'
        test_root = 'Software\\Classes\\LtMAO.Tests'
        menu_path = (
            test_root + '\\shell\\' + winlt.Context.MENU_KEY
            + '\\ExtendedSubCommandsKey\\Shell\\LFI\\command'
        )
        legacy_path = test_root + '\\shell\\' + winlt.Context.LEGACY_MENU_KEY

        try:
            winlt.Context.create_submenu(
                shell=test_shell,
                sub_commands=['LFI'],
                icon_file=os.path.abspath(__file__),
            )
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                menu_path,
                0,
                winreg.KEY_READ,
            ) as command_key:
                command, value_type = winreg.QueryValueEx(command_key, None)
                self.assertEqual(value_type, winreg.REG_SZ)
                self.assertIn('cli.py', command)

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                legacy_path,
                0,
                winreg.KEY_READ,
            ) as old_key:
                marker, value_type = winreg.QueryValueEx(old_key, 'LegacyDisable')
                self.assertEqual(value_type, winreg.REG_SZ)
                self.assertEqual(marker, '')
        finally:
            winlt.Context._delete_key_tree(winreg.HKEY_CURRENT_USER, test_root)


if __name__ == '__main__':
    unittest.main()
