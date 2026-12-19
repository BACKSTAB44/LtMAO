import importlib
import importlib.util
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



class StartupRegressionTests(unittest.TestCase):
    def test_hash_sync_is_started_before_gui_import_work(self):
        from unittest.mock import Mock, patch
        from LtMAO import hash_helper, setting

        entry_path = SRC / 'gui.py'
        spec = importlib.util.spec_from_file_location('ltmao_gui_entry_test', entry_path)
        entry = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(entry)

        events = []
        fake_thread = Mock()
        fake_thread.start.side_effect=lambda: events.append('thread_started')

        with (
            patch.object(setting, 'init', side_effect=lambda: events.append('settings_init')),
            patch.object(hash_helper, 'init', side_effect=lambda: events.append('hash_paths_init')),
            patch('threading.Thread', return_value=fake_thread) as thread_factory,
        ):
            entry.start_hash_sync()

        self.assertEqual(
            events,
            ['settings_init', 'hash_paths_init', 'thread_started'],
        )
        self.assertEqual(thread_factory.call_args.kwargs['name'], 'sync_ctdb_hashes')
        self.assertTrue(thread_factory.call_args.kwargs['daemon'])
        self.assertTrue(callable(thread_factory.call_args.kwargs['target']))

    def test_changelog_sync_does_not_require_the_lazy_widget(self):
        import ast

        source_path = SRC / 'LtMAO' / 'qtGUI' / '__init__.py'
        tree = ast.parse(source_path.read_text(encoding='utf-8'))
        sync = next(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == 'sync_changelog'
        )
        self.assertEqual(len(sync.args.args), 0)
        calls = [
            node for node in ast.walk(sync)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == 'emit'
        ]
        self.assertTrue(calls, 'Changelog result should be sent through the Qt signal bridge')

    def test_parser_package_uses_lazy_exports(self):
        import ast

        source_path = SRC / 'LtMAO' / 'pyRitoFile' / '__init__.py'
        tree = ast.parse(source_path.read_text(encoding='utf-8'))
        eager_parser_imports = [
            node for node in tree.body
            if isinstance(node, ast.ImportFrom)
            and node.module not in ('importlib',)
        ]
        self.assertEqual(eager_parser_imports, [])
        self.assertTrue(any(
            isinstance(node, ast.FunctionDef) and node.name == '__getattr__'
            for node in tree.body
        ))

    def test_extractor_worker_budget_leaves_cpu_capacity_available(self):
        from unittest.mock import patch
        from LtMAO import hash_helper

        with patch.object(hash_helper.os, 'cpu_count', return_value=8):
            self.assertEqual(hash_helper._extract_worker_count(20), 3)
        with patch.object(hash_helper.os, 'cpu_count', return_value=4):
            self.assertEqual(hash_helper._extract_worker_count(20), 2)
        with patch.object(hash_helper.os, 'cpu_count', return_value=2):
            self.assertEqual(hash_helper._extract_worker_count(20), 1)
        self.assertEqual(hash_helper._extract_worker_count(1), 1)
        self.assertEqual(hash_helper._extract_worker_count(0), 0)

    def test_theme_color_is_cached_after_first_launch(self):
        import ast

        source_path = SRC / 'LtMAO' / 'qtGUI' / '__init__.py'
        tree = ast.parse(source_path.read_text(encoding='utf-8'))
        init_theme = next(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == 'init_theme'
        )
        imports = [
            node for node in ast.walk(init_theme)
            if isinstance(node, ast.Import)
            and any(alias.name == 'colorthief' for alias in node.names)
        ]
        self.assertEqual(len(imports), 1)
        cache_miss_branch = next(
            node for node in init_theme.body
            if isinstance(node, ast.If) and imports[0] in node.orelse
        )
        self.assertIn(imports[0], cache_miss_branch.orelse)
        self.assertTrue(any(
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == 'set'
            for node in ast.walk(cache_miss_branch)
        ))


    def test_elevated_explorer_success_is_written_to_status_file(self):
        import ctypes
        import types
        from unittest.mock import Mock, patch

        import LtMAO
        from LtMAO import setting

        entry_path = SRC / 'gui.py'
        spec = importlib.util.spec_from_file_location('ltmao_gui_winlt_test', entry_path)
        entry = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(entry)

        fake_context = types.SimpleNamespace(
            submenus={},
            create_contexts=Mock(),
            remove_contexts=Mock(),
        )
        fake_winlt = types.SimpleNamespace(Context=fake_context)
        fake_user32 = types.SimpleNamespace(MessageBoxW=Mock())
        fake_windll = types.SimpleNamespace(user32=fake_user32)

        with tempfile.TemporaryDirectory() as directory:
            status_file = os.path.join(directory, 'result.status')
            with (
                patch.object(setting, 'init'),
                patch('os.chdir'),
                patch.object(LtMAO, 'winLT', fake_winlt, create=True),
                patch.object(ctypes, 'windll', fake_windll, create=True),
            ):
                entry.run_winlt_admin_action('set', status_file)

            with open(status_file, 'r', encoding='utf-8') as source:
                result = source.read()
            self.assertEqual(
                result,
                'winLT: Finish: Set Explorer Contexts (administrator)',
            )
            fake_context.create_contexts.assert_called_once()
            fake_user32.MessageBoxW.assert_not_called()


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
    def test_hash_table_writer_sorts_by_mapped_path(self):
        filename = 'hashes.binentries.txt'
        path = self.hh.ExtractedHashes.local_file(filename)
        entries = {
            '00000003': 'Characters/Rengar/Skins/Skin2/Particles/Zed',
            '00000001': 'Characters/Rengar/Skins/Skin0/Particles/Alpha',
            '00000002': 'Characters/Rengar/Skins/Skin1/Particles/Beta',
        }

        self.hh.CustomHashes._write_table(path, entries)

        with open(path, 'r', encoding='utf-8') as extracted:
            rows = extracted.read().splitlines()
        self.assertEqual(
            [row.split(' ', 1)[1] for row in rows],
            sorted(entries.values()),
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
    def test_object_body_hash_width_resolver_matches_sized_record(self):
        from LtMAO.pyRitoFile.bin import BIN
        from LtMAO.pyRitoFile.hash_width import (
            resolve_object_body_hash_widths,
            resolve_object_hash_widths,
        )

        entry_hash = 0x11111111
        property_hash = 0x22222222
        entry_type = 0x33333333
        wide_value = 0x123456789ABCDEF0

        for value_format, value in (('<I', 0x12345678), ('<Q', wide_value)):
            with self.subTest(value_format=value_format):
                body = (
                    struct.pack('<IH', entry_hash, 1)
                    + struct.pack('<IB', property_hash, 17)
                    + struct.pack(value_format, value)
                )
                sized_record = struct.pack('<I', len(body)) + body
                self.assertEqual(
                    resolve_object_body_hash_widths(body),
                    resolve_object_hash_widths(sized_record),
                )

                wad_bin = (
                    b'PROP'
                    + struct.pack('<III', 3, 0, 1)
                    + struct.pack('<I', entry_type)
                    + sized_record
                )
                parsed = BIN().read(wad_bin, raw=True)
                expected_width = 16 if value_format == '<Q' else 8
                self.assertEqual(
                    parsed.entries[0].data[0].data,
                    f'{value:0{expected_width}x}',
                )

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
    def test_raw_bytes_stream_supports_seek_read_and_eof(self):
        from LtMAO.pyRitoFile.stream import BytesStream

        payload = b'abcdef'
        with BytesStream.reader(payload, raw=True) as stream:
            self.assertEqual(stream.read(2), b'ab')
            self.assertEqual(stream.tell(), 2)
            stream.seek(1)
            self.assertEqual(stream.read(3), b'bcd')
            stream.seek(20)
            self.assertEqual(stream.read(), b'')
            self.assertEqual(stream.tell(), 20)
            stream.seek(0)
            self.assertEqual(stream.raw(), payload)

    def test_binary_structs_are_reused(self):
        from LtMAO.pyRitoFile.stream import _get_struct

        self.assertIs(_get_struct('<I'), _get_struct('<I'))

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


@unittest.skipUnless(os.name == 'nt', 'UAC elevation is Windows-only')
class WinLTElevationRegressionTests(unittest.TestCase):
    def test_context_operation_uses_windows_runas_verb(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch

        winlt = importlib.import_module('LtMAO.winLT')
        shell = SimpleNamespace(ShellExecuteW=Mock(return_value=33))
        fake_windll = SimpleNamespace(shell32=shell)

        with patch.object(winlt.ctypes, 'windll', fake_windll, create=True):
            self.assertTrue(winlt.Context._launch_elevated('set'))

        args = shell.ShellExecuteW.call_args.args
        self.assertEqual(args[1], 'runas')
        self.assertEqual(args[2], winlt.pythonw_file)
        self.assertIn('--winlt-set', args[3])
        self.assertEqual(args[4], winlt.ROOT_DIR)

    def test_shortcut_creation_initializes_and_uninitializes_com(self):
        from types import ModuleType, SimpleNamespace
        from unittest.mock import Mock, patch

        winlt = importlib.import_module('LtMAO.winLT')
        pythoncom = ModuleType('pythoncom')
        pythoncom.CoInitialize = Mock()
        pythoncom.CoUninitialize = Mock()

        shortcut = SimpleNamespace(save=Mock())
        shell = SimpleNamespace(
            CreateShortCut=Mock(return_value=shortcut)
        )
        client = ModuleType('win32com.client')
        client.Dispatch = Mock(return_value=shell)
        win32com = ModuleType('win32com')
        win32com.__path__ = []
        bootstrap = ModuleType('pywin32_bootstrap')

        with patch.dict(
            sys.modules,
            {
                'pythoncom': pythoncom,
                'pywin32_bootstrap': bootstrap,
                'win32com': win32com,
                'win32com.client': client,
            },
        ):
            winlt.Shortcut.create_shortcut(
                os.path.join(tempfile.gettempdir(), 'LtMAO-test.lnk'),
                os.path.join(tempfile.gettempdir(), 'LtMAO-test.ico'),
            )

        pythoncom.CoInitialize.assert_called_once_with()
        pythoncom.CoUninitialize.assert_called_once_with()
        client.Dispatch.assert_called_once_with('WScript.Shell')
        shortcut.save.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
