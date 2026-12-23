import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from LtMAO import bumpath, bumpath_worker


class BumpathRegressionTests(unittest.TestCase):
    def setUp(self):
        self.engine = bumpath.Bum()

    def test_native_window_hit_testing_uses_standard_caption_and_resize_regions(self):
        try:
            from LtMAO.qtGUI import native_hit_test_code
        except ModuleNotFoundError as error:
            if error.name == "PySide6":
                self.skipTest("PySide6 is unavailable in the regression environment")
            raise

        self.assertEqual(native_hit_test_code(300, 20, 800, 600), 2)
        self.assertEqual(native_hit_test_code(300, 2, 800, 600), 12)
        self.assertEqual(native_hit_test_code(2, 300, 800, 600), 10)
        self.assertEqual(native_hit_test_code(798, 300, 800, 600), 11)
        self.assertEqual(native_hit_test_code(300, 598, 800, 600), 15)
        self.assertEqual(native_hit_test_code(2, 2, 800, 600), 13)
        self.assertEqual(native_hit_test_code(798, 598, 800, 600), 17)
        self.assertIsNone(native_hit_test_code(-1, 20, 800, 600))
        self.assertEqual(
            native_hit_test_code(-1, 0, 800, 600, on_interactive=True),
            1,
        )
        self.assertEqual(
            native_hit_test_code(800, 0, 800, 600, on_interactive=True),
            1,
        )
        self.assertEqual(
            native_hit_test_code(799, 0, 800, 600, on_interactive=True),
            1,
        )
        self.assertEqual(
            native_hit_test_code(799, 20, 800, 600, on_interactive=True),
            1,
        )
        self.assertEqual(
            native_hit_test_code(2, 300, 800, 600, expanded=True),
            1,
        )
        self.assertEqual(
            native_hit_test_code(798, 300, 800, 600, expanded=True),
            1,
        )
        self.assertEqual(
            native_hit_test_code(300, 598, 800, 600, expanded=True),
            1,
        )
        # Expanded titlebar points must remain Qt client input so the custom
        # drag-restore handler can restore and move the window.
        self.assertEqual(
            native_hit_test_code(300, 20, 800, 600, expanded=True),
            1,
        )
        # A maximized window has no resize hit targets, including its corners.
        for point in (
            (2, 300), (798, 300), (300, 598),
            (2, 2), (798, 598), (300, 2), (300, 20), (300, 2),
        ):
            self.assertEqual(
                native_hit_test_code(*point, 800, 600, maximized=True),
                1,
            )
        # The caption-button Fitts target stays clickable even beyond the
        # window's client rectangle at the physical top/right screen edge.
        self.assertEqual(
            native_hit_test_code(805, -5, 800, 600, maximized=True, on_interactive=True),
            1,
        )

    def test_native_titlebar_move_uses_window_system_move(self):
        try:
            from LtMAO.qtGUI import start_native_window_move
        except ModuleNotFoundError as error:
            if error.name == "PySide6":
                self.skipTest("PySide6 is unavailable in the regression environment")
            raise

        handle = SimpleNamespace(startSystemMove=Mock(return_value=True))
        window = SimpleNamespace(windowHandle=lambda: handle)
        self.assertTrue(start_native_window_move(window))
        handle.startSystemMove.assert_called_once_with()

        unsupported = SimpleNamespace(windowHandle=lambda: None)
        self.assertFalse(start_native_window_move(unsupported))

    def test_rectangle_button_uses_real_maximized_state_and_restores_saved_geometry(self):
        try:
            from LtMAO import qtGUI
        except ModuleNotFoundError as error:
            if error.name == "PySide6":
                self.skipTest("PySide6 is unavailable in the regression environment")
            raise

        no_state = qtGUI.Qt.WindowState.WindowNoState
        maximized = qtGUI.Qt.WindowState.WindowMaximized

        class FakeGeometry:
            def __init__(self, rect):
                self.rect = rect

            def isValid(self):
                return True

            def x(self):
                return self.rect[0]

            def y(self):
                return self.rect[1]

            def width(self):
                return self.rect[2]

            def height(self):
                return self.rect[3]

        class FakeWindow:
            def __init__(self):
                self.state = no_state
                self.rect = (100, 80, 1280, 640)
                self.calls = []

            def windowState(self):
                return self.state

            def geometry(self):
                return FakeGeometry(self.rect)

            def showMaximized(self):
                self.calls.append("maximize")
                self.state = maximized

            def showNormal(self):
                self.calls.append("restore")
                self.state = no_state

            def setGeometry(self, *geometry):
                self.rect = tuple(geometry)
                self.calls.append(("geometry", self.rect))

        window = FakeWindow()
        fake_widgets = SimpleNamespace(
            main_window=window,
            last_non_minimized_window_state=no_state,
            restore_state_after_minimize=None,
            normal_window_geometry=(100, 80, 1280, 640),
            window_is_expanded=False,
            window_state_generation=0,
            maximize_button=None,
        )

        with (
            patch.object(qtGUI, "qtwidgets", fake_widgets),
            patch.object(qtGUI, "update_maximize_button"),
            patch.object(qtGUI, "save_window_geometry"),
            patch.object(qtGUI.setting, "set"),
            patch.object(qtGUI.setting, "save"),
            patch.object(qtGUI.QTimer, "singleShot"),
        ):
            qtGUI.toggle_window_maximize(window)
            self.assertTrue(fake_widgets.window_is_expanded)
            self.assertEqual(window.windowState(), maximized)

            qtGUI.toggle_window_maximize(window)
            self.assertFalse(fake_widgets.window_is_expanded)
            self.assertEqual(window.windowState(), no_state)
            self.assertEqual(window.rect, (100, 80, 1280, 640))

        self.assertEqual(fake_widgets.last_non_minimized_window_state, no_state)

    def test_rectangle_button_restores_native_snap_when_qt_state_bit_is_missing(self):
        try:
            from LtMAO import qtGUI
        except ModuleNotFoundError as error:
            if error.name == "PySide6":
                self.skipTest("PySide6 is unavailable in the regression environment")
            raise

        no_state = qtGUI.Qt.WindowState.WindowNoState

        class FakeGeometry:
            def __init__(self, rect):
                self.rect = rect

            def isValid(self):
                return True

            def x(self):
                return self.rect[0]

            def y(self):
                return self.rect[1]

            def width(self):
                return self.rect[2]

            def height(self):
                return self.rect[3]

        class FakeWindow:
            def __init__(self):
                self.state = no_state
                self.rect = (0, 0, 1920, 1080)
                self.calls = []

            def windowState(self):
                return self.state

            def geometry(self):
                return FakeGeometry(self.rect)

            def showNormal(self):
                self.calls.append("restore")
                self.state = no_state

            def setGeometry(self, *geometry):
                self.rect = tuple(geometry)
                self.calls.append(("geometry", self.rect))

        window = FakeWindow()
        fake_widgets = SimpleNamespace(
            main_window=window,
            last_non_minimized_window_state=qtGUI.Qt.WindowState.WindowMaximized,
            restore_state_after_minimize=None,
            normal_window_geometry=(100, 80, 1280, 640),
            window_is_expanded=True,
            native_window_is_maximized=True,
            window_state_generation=0,
            maximize_button=None,
        )

        with (
            patch.object(qtGUI, "qtwidgets", fake_widgets),
            patch.object(qtGUI, "_native_window_is_maximized", return_value=True),
            patch.object(qtGUI, "update_maximize_button"),
            patch.object(qtGUI.setting, "set"),
            patch.object(qtGUI.setting, "save"),
            patch.object(qtGUI.QTimer, "singleShot"),
        ):
            qtGUI.toggle_window_maximize(window)

        self.assertIn("restore", window.calls)
        self.assertEqual(window.rect, (100, 80, 1280, 640))
        self.assertFalse(fake_widgets.window_is_expanded)
        self.assertFalse(fake_widgets.native_window_is_maximized)

    def test_display_state_uses_live_native_restore_over_stale_qt_maximized_flag(self):
        try:
            from LtMAO import qtGUI
        except ModuleNotFoundError as error:
            if error.name == "PySide6":
                self.skipTest("PySide6 is unavailable in the regression environment")
            raise

        class FakeWindow:
            def windowState(self):
                return qtGUI.Qt.WindowState.WindowMaximized

        fake_widgets = SimpleNamespace(
            restore_state_after_minimize=None,
            last_non_minimized_window_state=qtGUI.Qt.WindowState.WindowMaximized,
            window_is_expanded=True,
            native_window_is_maximized=True,
        )
        window = FakeWindow()

        with (
            patch.object(qtGUI, "qtwidgets", fake_widgets),
            patch.object(qtGUI, "_query_native_window_is_maximized", return_value=False),
        ):
            self.assertEqual(
                qtGUI._window_display_state(window),
                qtGUI.Qt.WindowState.WindowNoState,
            )
            self.assertFalse(qtGUI._window_is_expanded(window))

    def test_missing_only_tree_filter_hides_objects_without_missing_references(self):
        tree = {
            "present-only": {
                "present": (True, "assets/characters/rengar/body.skn"),
            },
            "missing-only": {
                "missing": (False, "assets/characters/rengar/missing.skn"),
            },
            "mixed": {
                "present": (True, "assets/characters/rengar/texture.tex"),
                "missing": (False, "assets/characters/rengar/missing.anm"),
            },
            "legacy-missing": (
                (False, "assets/characters/rengar/legacy-missing.skl"),
            ),
            "empty": {},
        }

        self.assertEqual(
            bumpath.visible_tree_entry_hashes(tree, missing_only=False),
            ["present-only", "missing-only", "mixed", "legacy-missing"],
        )
        self.assertEqual(
            bumpath.visible_tree_entry_hashes(tree, missing_only=True),
            ["missing-only", "mixed", "legacy-missing"],
        )

    def test_missing_only_filter_never_mutates_full_scanned_tree(self):
        tree = {
            "present-only": {
                "present": (True, "assets/characters/rengar/body.skn"),
            },
            "missing-only": {
                "missing": (False, "assets/characters/rengar/missing.skn"),
            },
        }
        original = {
            entry_hash: dict(references)
            for entry_hash, references in tree.items()
        }

        # Simulate repeatedly toggling the display filter. The full indexed
        # result must remain byte-for-byte equivalent as the view changes.
        for missing_only in (True, False, True, False):
            bumpath.visible_tree_entry_hashes(
                tree, missing_only=missing_only
            )
            self.assertEqual(tree, original)

    def _create_hashed_link_source(self, source, logical_path):
        os.makedirs(os.path.join(source, "data", "characters", "rengar", "skins"), exist_ok=True)
        root_relative = "data/characters/rengar/skins/skin0.bin"
        root_full = os.path.join(source, *root_relative.split("/"))
        hashed_key = "1234567890abcdef"

        def fake_raw_to_hex(path):
            return (
                hashed_key
                if bumpath._relative_path(path) == bumpath._relative_path(logical_path)
                else "fedcba9876543210"
            )

        with (
            patch.object(
                bumpath.WADHasher, "raw_to_hex", side_effect=fake_raw_to_hex
            ),
            patch.object(
                bumpath.WADHasher,
                "normalized_path_to_hex",
                return_value="eeeeeeeeeeeeeeee",
            ),
        ):
            with open(root_full, "wb") as handle:
                handle.write(b"root")
            hashed_name = hashed_key + ".bin"
            hashed_full = os.path.join(source, hashed_name)
            with open(hashed_full, "wb") as handle:
                handle.write(b"hashed companion")
            with open(os.path.join(source, "hashed_files.json"), "w", encoding="utf-8") as handle:
                import json
                json.dump({hashed_name: logical_path}, handle)
            self.engine.add_source_dirs([source])
        return root_relative, hashed_name, root_full, hashed_full

    def test_hashed_bin_manifest_keeps_logical_path_for_link_cleanup(self):
        logical_path = (
            "DATA/Characters/Rengar/Rengar_Multi_Skins_Root_"
            + "_".join(f"Skins_Skin{i}" for i in range(60))
            + ".bin"
        )
        with tempfile.TemporaryDirectory() as source, tempfile.TemporaryDirectory() as output:
            root_relative, hashed_name, _root_full, hashed_full = (
                self._create_hashed_link_source(source, logical_path)
            )
            self.assertGreater(len(os.path.basename(logical_path)), 255)
            root_key = self.engine._source_key(root_relative)
            linked_key = self.engine._source_key(logical_path)
            self.assertIsNotNone(root_key)
            self.assertIsNotNone(linked_key)
            # The source retains the physical hash filename for Windows-safe
            # output, while the manifest and path hash resolve the logical link.
            self.assertEqual(
                self.engine.source_files[linked_key],
                (hashed_full, hashed_name),
            )
            self.assertEqual(
                self.engine._relative_files[bumpath._relative_path(logical_path)],
                linked_key,
            )
            self.assertEqual(
                self.engine._source_key(hashed_name),
                linked_key,
            )

            main_path = os.path.join(output, "skin0.bin")
            linked_output = os.path.join(output, hashed_name)
            for path in (main_path, linked_output):
                with open(path, "wb") as handle:
                    handle.write(b"stub")

            retained_character_root = "DATA/Characters/Rengar/Rengar.bin"
            main = SimpleNamespace(
                entries=[SimpleNamespace(hash="root-entry")],
                links=[logical_path, retained_character_root],
            )
            child_entry = SimpleNamespace(hash="cac-entry")
            linked = SimpleNamespace(entries=[child_entry], links=[])
            with patch.object(bumpath, "_write_bin"):
                merged = self.engine._combine_linked(
                    root_key,
                    {root_key: [linked_key], linked_key: []},
                    {root_key: main_path, linked_key: linked_output},
                    parsed_bins={root_key: main, linked_key: linked},
                )

            self.assertEqual(merged, 1)
            self.assertIn(child_entry, main.entries)
            self.assertEqual(main.links, [retained_character_root])
            self.assertFalse(os.path.exists(linked_output))

    def test_split_vfx_moves_every_entry_from_linked_vfx_bin_when_root_has_no_vfx(self):
        logical_path = (
            "DATA/Characters/Rengar/Rengar_Multi_Skins_"
            + "_".join(f"Skins_Skin{i}" for i in range(35))
            + ".bin"
        )
        with tempfile.TemporaryDirectory() as source, tempfile.TemporaryDirectory() as output:
            root_relative, _hashed_name, _root_full, _hashed_full = (
                self._create_hashed_link_source(source, logical_path)
            )
            self.assertGreater(len(os.path.basename(logical_path)), 255)
            linked_key = self.engine._source_key(logical_path)
            skin_entry = SimpleNamespace(hash="skin-root", type="skin-class")
            root_bin = SimpleNamespace(entries=[skin_entry], links=[logical_path], patches=[])
            linked_vfx = SimpleNamespace(hash="linked-vfx", type="vfx-class", data=[])
            linked_future_object = SimpleNamespace(
                hash="linked-future", type="invented-future-class", data=[]
            )
            linked_bin = SimpleNamespace(
                entries=[linked_vfx, linked_future_object],
                links=[],
                patches=[],
            )
            output_bins = {}
            bin_path = os.path.join(
                output, "data", "characters", "rengar", "skins", "skin0.bin"
            )
            with patch.object(bumpath.BINHasher, "raw_to_hex", return_value="vfx-class"):
                split_path = self.engine._split_vfx_bin(
                    bin_path,
                    output,
                    bin_file=root_bin,
                    linked_bin_files={linked_key: linked_bin},
                    write=False,
                    output_bin_objects=output_bins,
                )
            self.assertTrue(split_path)
            self.assertEqual(
                output_bins[split_path].entries,
                [linked_vfx, linked_future_object],
            )
            self.assertEqual(root_bin.entries, [skin_entry])
            self.assertEqual(
                root_bin.links,
                ["DATA/Characters/Rengar/Rengar_vfx_skin0.bin"],
            )
            self.assertEqual(linked_bin.entries, [])

    def test_skip_audio_preserves_bnk_and_wpk_string_references(self):
        for extension in (".bnk", ".wpk"):
            with self.subTest(extension=extension):
                path = (
                    "Assets/Characters/Rengar/Audio/"
                    + "Rengar_VO"
                    + extension
                )
                self.assertTrue(
                    self.engine._skip_audio_reference(path, skip_audio_files=True)
                )
                result = self.engine._repath_typed_value(
                    path,
                    bumpath.BINType.STRING,
                    "custom",
                    {},
                    {},
                    skip_audio_files=True,
                )
                self.assertEqual(result, path)

    def test_skip_audio_preserves_hashed_bnk_and_wpk_references(self):
        for extension in (".bnk", ".wpk"):
            with self.subTest(extension=extension):
                path = (
                    "Assets/Characters/Rengar/Audio/"
                    + "Rengar_VO"
                    + extension
                )
                raw_hash = "0123456789abcdef"
                file_hash_paths = {}
                with (
                    patch.object(self.engine, "_resolve_path", return_value=path),
                    patch.object(self.engine, "_source_key", return_value="present"),
                ):
                    result = self.engine._repath_typed_value(
                        raw_hash,
                        bumpath.BINType.FILE,
                        "custom",
                        {},
                        file_hash_paths,
                        skip_audio_files=True,
                    )
                self.assertEqual(result, raw_hash)
                self.assertEqual(file_hash_paths, {})

    def test_custom_file_hash_resolves_from_current_source_folder(self):
        path = "Assets/Characters/Rengar/Animations/Run.anm"
        file_hash = "1234567890abcdef"
        # Pyntex builds this local XXH64 index before consulting global tables.
        with (
            patch.object(
                bumpath.WADHasher,
                "raw_to_hex",
                return_value=file_hash,
            ),
            patch.object(
                bumpath.WADHasher,
                "normalized_path_to_hex",
                return_value=file_hash,
            ),
        ):
            self.engine._index_source_file(
                "source/Assets/Characters/Rengar/Animations/Run.anm",
                path,
            )

        self.assertEqual(
            self.engine._resolve_path(file_hash, bumpath.BINType.FILE, {}),
            "assets/characters/rengar/animations/run.anm",
        )
        found = []
        bumpath._walk_typed_paths(
            file_hash,
            bumpath.BINType.FILE,
            {},
            found,
            custom_file_paths=self.engine._custom_file_paths,
        )
        self.assertEqual(
            found,
            [("assets/characters/rengar/animations/run.anm", "file")],
        )

    def test_hashed_non_bin_files_are_repathed_and_copied_to_sequential_folder(self):
        module = bumpath.pyRitoFile.bin
        source_names = (
            "0xaaaaaaaaaaaaaaaa.anm",
            "0xbbbbbbbbbbbbbbbb.tex",
        )
        raw_hashes = (
            "aaaaaaaaaaaaaaaa",
            "bbbbbbbbbbbbbbbb",
        )
        payloads = (b"ANIMATION PAYLOAD", b"TEXTURE PAYLOAD")
        new_hashes = {
            "assets/bum/hashed/hashed_01.anm": "1234567890abcdef",
            "assets/bum/hashed/hashed_02.tex": "fedcba0987654321",
        }

        with tempfile.TemporaryDirectory() as source, tempfile.TemporaryDirectory() as output:
            for name, payload in zip(source_names, payloads):
                full_path = os.path.join(source, name)
                with open(full_path, "wb") as handle:
                    handle.write(payload)
                with patch.object(
                    bumpath.WADHasher,
                    "raw_to_hex",
                    side_effect=lambda value: "source-index:" + value,
                ):
                    self.engine._index_source_file(full_path, name)

            # The source index must use the hash embedded in each filename.
            self.assertEqual(
                {
                    raw_hash: self.engine._custom_file_paths[raw_hash]
                    for raw_hash in raw_hashes
                },
                dict(zip(raw_hashes, source_names)),
            )

            fields = [
                module.BINField(
                    hash=f"{index + 1:08x}",
                    type=module.BINType.FILE,
                    data=raw_hash,
                )
                for index, raw_hash in enumerate(raw_hashes)
            ]
            bin_file = SimpleNamespace(
                entries=[
                    SimpleNamespace(hash="entry0001", data=fields)
                ],
                patches=[],
            )

            # This exercises the same local FILE-hash lookup used by Bumpath's
            # GUI scan, without supplying a fake hashes.game lookup result.
            references = self.engine._collect_references_for_bin(
                bin_file, {}
            )
            self.assertEqual(
                {path for path, _prefix in references},
                set(source_names),
            )

            self.engine._hashed_asset_paths = (
                self.engine._build_hashed_asset_paths(references)
            )
            self.assertEqual(
                self.engine._hashed_asset_paths,
                {
                    source_names[0]: "assets/bum/hashed/hashed_01.anm",
                    source_names[1]: "assets/bum/hashed/hashed_02.tex",
                },
            )
            self.assertFalse(
                bumpath._is_hashed_non_bin_path("0x3333333333333333.bin")
            )

            file_hash_paths = {}
            with patch.object(
                bumpath.WADHasher,
                "raw_to_hex",
                side_effect=lambda path: new_hashes[path],
            ):
                self.engine._repath_bin_contents(
                    bin_file,
                    {},
                    file_hash_paths,
                )

            self.assertEqual(
                [field.data for field in fields],
                [
                    "1234567890abcdef",
                    "fedcba0987654321",
                ],
            )
            self.assertEqual(
                file_hash_paths,
                {
                    "1234567890abcdef": "assets/bum/hashed/hashed_01.anm",
                    "fedcba0987654321": "assets/bum/hashed/hashed_02.tex",
                },
            )

            copied = self.engine._copy_referenced_assets(output, references)
            self.assertEqual(copied, 2)
            for index, payload in enumerate(payloads, 1):
                extension = os.path.splitext(source_names[index - 1])[1]
                output_path = os.path.join(
                    output,
                    "assets",
                    "bum",
                    "hashed",
                    f"hashed_{index:02d}{extension}",
                )
                with open(output_path, "rb") as handle:
                    self.assertEqual(handle.read(), payload)

    def test_scan_includes_hash_named_payloads_for_gui_tree(self):
        module = bumpath.pyRitoFile.bin
        source_name = "0xaaaaaaaaaaaaaaaa.anm"
        raw_hash = "aaaaaaaaaaaaaaaa"
        root_bin_relative = (
            "data/characters/rengar/skins/skin0.bin"
        )

        with tempfile.TemporaryDirectory() as source:
            root_bin_path = os.path.join(source, *root_bin_relative.split("/"))
            os.makedirs(os.path.dirname(root_bin_path), exist_ok=True)
            with open(root_bin_path, "wb") as handle:
                handle.write(b"synthetic BIN placeholder")

            hashed_path = os.path.join(source, source_name)
            with open(hashed_path, "wb") as handle:
                handle.write(b"ANIMATION PAYLOAD")

            # Exercise the real folder walk and source index used by the worker.
            # Stub only the secondary source-file key; the BIN FILE hash lookup
            # under test must still use the actual 16-digit filename stem.
            with patch.object(
                bumpath.WADHasher,
                "raw_to_hex",
                side_effect=lambda value: "source-index:" + value,
            ):
                self.engine.add_source_dirs([source])
            root_key = self.engine.source_skins[0][0]
            self.engine.source_bins[root_key] = True

            fake_bin = SimpleNamespace(
                links=[],
                entries=[
                    SimpleNamespace(
                        hash="entry0001",
                        data=[
                            module.BINField(
                                hash="00000001",
                                type=module.BINType.FILE,
                                data=raw_hash,
                            )
                        ],
                    )
                ],
                patches=[],
            )
            with (
                patch("LtMAO.bumpath._read_bin", return_value=fake_bin),
                patch.object(
                    bumpath.hash_helper.Storage,
                    "read_all_hashes",
                ),
                patch.object(
                    bumpath.hash_helper.Storage,
                    "hashtables",
                    {},
                    create=True,
                ),
            ):
                scanned = self.engine.scan(
                    selected_bins=[root_key],
                    keep_hash_cache=True,
                )

            self.assertIn("entry0001", scanned)
            self.assertEqual(
                list(scanned["entry0001"].values()),
                [(True, source_name)],
            )

    def test_unresolved_file_hash_is_left_unchanged(self):
        raw_hash = "fedcba9876543210"
        file_hash_paths = {}
        result = self.engine._repath_typed_value(
            raw_hash,
            bumpath.BINType.FILE,
            "custom",
            {},
            file_hash_paths,
        )
        self.assertEqual(result, raw_hash)
        self.assertEqual(file_hash_paths, {})

    def test_resolved_file_hash_without_local_payload_is_left_unchanged(self):
        raw_hash = "fedcba9876543210"
        file_hash_paths = {}
        with patch.object(
            self.engine,
            "_resolve_path",
            return_value="assets/characters/rengar/animations/run.anm",
        ), patch.object(self.engine, "_source_key", return_value=None):
            result = self.engine._repath_typed_value(
                raw_hash,
                bumpath.BINType.FILE,
                "custom",
                {},
                file_hash_paths,
            )
        self.assertEqual(result, raw_hash)
        self.assertEqual(file_hash_paths, {})

    def test_skip_audio_copies_bnk_and_wpk_unchanged_to_original_paths(self):
        with tempfile.TemporaryDirectory() as source, tempfile.TemporaryDirectory() as output:
            source_files = {}
            expected = {}
            for relative_path, data in (
                ("assets/characters/rengar/audio/rengar.bnk", b"BNK DATA"),
                ("assets/characters/rengar/audio/rengar.wpk", b"WPK DATA"),
            ):
                full_path = os.path.join(source, *relative_path.split("/"))
                os.makedirs(os.path.dirname(full_path), exist_ok=True)
                with open(full_path, "wb") as handle:
                    handle.write(data)
                source_files[relative_path] = (full_path, relative_path)
                expected[relative_path] = data

            self.engine.source_files = source_files
            copied = self.engine._copy_unchanged_audio_files(output)

            self.assertEqual(copied, 2)
            for relative_path, data in expected.items():
                output_path = os.path.join(output, *relative_path.split("/"))
                with open(output_path, "rb") as handle:
                    self.assertEqual(handle.read(), data)

    def test_files_txt_contains_every_asset_and_data_path(self):
        with tempfile.TemporaryDirectory() as output:
            expected_paths = {
                "assets/bum/characters/rengar/animations/run.anm",
                "assets/bum/loadscreen/rengar.dds",
                "assets/bum/characters/rengar/audio/rengar.bnk",
                "data/characters/rengar/skins/skin2.bin",
                "other/readme.txt",
            }
            for relative_path in expected_paths:
                full_path = os.path.join(output, *relative_path.split("/"))
                os.makedirs(os.path.dirname(full_path), exist_ok=True)
                with open(full_path, "wb") as handle:
                    handle.write(b"test")

            empty_dir = os.path.join(output, "assets", "empty", "nested")
            os.makedirs(empty_dir, exist_ok=True)
            with patch.object(
                bumpath.os, "walk", wraps=os.walk
            ) as walk:
                count = self.engine._write_files_manifest(output)

            self.assertEqual(walk.call_count, 1)
            # The manifest writer does not own directory cleanup; Bumpath
            # performs that as a separate bottom-up pass after writing it.
            self.assertTrue(
                os.path.isdir(os.path.join(output, "assets", "empty", "nested"))
            )
            manifest_path = os.path.join(output, "files.txt")
            with open(manifest_path, "r", encoding="utf-8") as handle:
                manifest_paths = set(handle.read().splitlines())

            self.assertEqual(count, len(expected_paths))
            self.assertEqual(manifest_paths, expected_paths)


    def test_bumpath_emits_flushed_start_log_before_hash_loading(self):
        events = []
        engine = bumpath.Bum()
        engine.source_bins = {"selected": True}
        engine.source_files = {
            "selected": (
                "root.bin",
                "data/characters/rengar/skins/skin0.bin",
            )
        }

        def record_print(*args, **kwargs):
            events.append(("print", args[0], kwargs))

        def record_hash_load():
            events.append(("hash_load",))

        empty_bin = SimpleNamespace(links=[], entries=[], patches=[])
        with tempfile.TemporaryDirectory() as output:
            with (
                patch("builtins.print", side_effect=record_print),
                patch.object(
                    bumpath.hash_helper.Storage,
                    "read_all_hashes",
                    side_effect=record_hash_load,
                ),
                patch.object(bumpath.hash_helper.Storage, "free_all_hashes"),
                patch.object(bumpath.hash_helper.Storage, "hashtables", {}),
                patch.object(bumpath, "_read_bin", return_value=empty_bin),
                patch.object(bumpath, "_write_bin"),
                patch.object(engine, "_repath_bin_contents"),
                patch.object(engine, "_collect_references_for_bin", return_value=set()),
            ):
                engine.bum(
                    output,
                    split_vfx=False,
                    keep_hash_cache=True,
                )

        self.assertGreaterEqual(len(events), 2)
        self.assertEqual(events[0][0], "print")
        self.assertIn("bumpath: Start:", events[0][1])
        self.assertTrue(events[0][2].get("flush"))
        self.assertEqual(events[1][0], "hash_load")

    def test_custom_prefix_lookup_normalizes_bin_entry_hash(self):
        self.engine.entry_prefix["12345678"] = "rengar"
        self.assertEqual(self.engine._prefix_for_entry(12345678), "rengar")

    def test_patch_reference_group_accepts_custom_prefix(self):
        self.engine.entry_prefix["__patches__"] = "rengar"
        self.assertEqual(
            self.engine._prefix_for_entry("__patches__"),
            "rengar",
        )

    def test_shared_asset_uses_one_custom_prefix_and_keeps_original_hierarchy(self):
        path = (
            "Assets/Characters/Rengar/Skins/Base/Particles/"
            "Rengar_Base_Z_WeaponTrail"
        )
        # This is the engine state after the user presses Apply Prefix.
        self.engine.default_prefix = "rengar"
        prefix_map = self.engine._build_asset_prefix_map({
            (path, "bum"),
            (path, "rengar"),
        })
        self.engine._asset_prefixes = prefix_map
        destination = bumpath.bum_path(
            path,
            prefix_map[bumpath._relative_path(path)],
        )
        rewritten = self.engine._repath_typed_value(
            path,
            bumpath.BINType.STRING,
            "bum",
            {},
            {},
        )
        self.assertEqual(rewritten, destination)
        self.assertEqual(
            destination,
            "Assets/rengar/Characters/Rengar/Skins/Base/Particles/"
            "Rengar_Base_Z_WeaponTrail",
        )
        self.assertNotIn("skin2_particles", destination.lower())

    def test_vfx_consolidation_no_longer_moves_assets_into_skin_folders(self):
        self.assertFalse(hasattr(self.engine, "_consolidate_vfx_bin"))


    def test_combine_linked_reuses_parsed_bin_objects(self):
        with tempfile.TemporaryDirectory() as output:
            main_path = os.path.join(output, "main.bin")
            linked_path = os.path.join(output, "linked.bin")
            for path in (main_path, linked_path):
                with open(path, "wb") as handle:
                    handle.write(b"placeholder")

            main_entry = SimpleNamespace(hash="11111111")
            linked_new_entry = SimpleNamespace(hash="22222222")
            linked_duplicate_entry = SimpleNamespace(hash="11111111")
            main = SimpleNamespace(
                entries=[main_entry],
                links=[
                    "data/characters/rengar/skins/skin1.bin",
                    "characters/Rengar/Rengar.bin",
                ],
            )
            linked = SimpleNamespace(
                entries=[linked_new_entry, linked_duplicate_entry],
                links=[],
            )
            self.engine.source_files = {
                "linked": (
                    "source/skin1.bin",
                    "data/characters/rengar/skins/skin1.bin",
                )
            }
            self.engine._relative_files = {
                "data/characters/rengar/skins/skin1.bin": "linked"
            }

            with (
                patch.object(
                    bumpath, "_read_bin",
                    side_effect=AssertionError("output BIN should not be reread"),
                ),
                patch.object(bumpath, "_write_bin") as write_bin,
            ):
                merged = self.engine._combine_linked(
                    "main",
                    {"main": ["linked"], "linked": []},
                    {"main": main_path, "linked": linked_path},
                    parsed_bins={"main": main, "linked": linked},
                )

            self.assertEqual(merged, 1)
            self.assertEqual(
                [entry.hash for entry in main.entries],
                ["11111111", "22222222"],
            )
            self.assertEqual(main.links, ["characters/Rengar/Rengar.bin"])
            self.assertFalse(os.path.exists(linked_path))
            write_bin.assert_called_once()

    def test_split_vfx_reuses_parsed_bin_object(self):
        with tempfile.TemporaryDirectory() as output:
            bin_path = os.path.join(
                output, "data", "characters", "rengar", "skins", "skin0.bin"
            )
            os.makedirs(os.path.dirname(bin_path), exist_ok=True)
            with open(bin_path, "wb") as handle:
                handle.write(b"placeholder")

            vfx_entry = SimpleNamespace(type="vfx-class")
            regular_entry = SimpleNamespace(type="regular-class")
            parsed = SimpleNamespace(
                entries=[vfx_entry, regular_entry],
                links=[],
            )
            captured = []

            def fake_write(bin_file, path):
                captured.append((bin_file, path))

            with (
                patch.object(
                    bumpath.BINHasher, "raw_to_hex",
                    return_value="vfx-class",
                ),
                patch.object(
                    bumpath.pyRitoFile.bin, "BIN",
                    side_effect=lambda **kwargs: SimpleNamespace(**kwargs),
                ),
                patch.object(
                    bumpath, "_read_bin",
                    side_effect=AssertionError("input BIN should not be reread"),
                ),
                patch.object(bumpath, "_write_bin", side_effect=fake_write),
            ):
                result = self.engine._split_vfx_bin(
                    bin_path, output, bin_file=parsed
                )

            self.assertTrue(result.endswith("rengar_vfx_skin0.bin"))
            self.assertEqual(parsed.entries, [regular_entry])
            self.assertEqual(parsed.links, ["DATA/Characters/Rengar/Rengar_vfx_skin0.bin"])
            self.assertEqual(len(captured), 2)
            self.assertEqual(captured[0][0].entries, [vfx_entry])

    def test_repath_bin_contents_preserves_dependency_link_paths(self):
        module = bumpath.pyRitoFile.bin
        link_paths = [
            "data/characters/rengar/animations/skin0.bin",
            "DATA/Characters/Rengar/Rengar_vfx_skin0.bin",
        ]
        bin_file = SimpleNamespace(
            links=list(link_paths),
            entries=[
                SimpleNamespace(
                    hash="11111111",
                    data=[
                        module.BINField(
                            hash="22222222",
                            type=module.BINType.STRING,
                            data="assets/characters/rengar/skins/body.skn",
                        )
                    ],
                )
            ],
            patches=[],
        )

        self.engine._repath_bin_contents(bin_file, {}, {})

        self.assertEqual(bin_file.links, link_paths)
        self.assertEqual(
            bin_file.entries[0].data[0].data,
            "assets/bum/characters/rengar/skins/body.skn",
        )

    def test_vfx_split_moves_every_entry_from_linked_vfx_bins(self):
        module = bumpath.pyRitoFile.bin
        with tempfile.TemporaryDirectory() as output:
            bin_path = os.path.join(
                output, "data", "characters", "rengar", "skins", "skin0.bin"
            )
            root_vfx = SimpleNamespace(hash="00000001", type="vfx-class", data=[])
            regular_entry = SimpleNamespace(
                hash="00000002",
                type="regular-class",
                data=[
                    module.BINField(hash="00000011", type=module.BINType.LINK, data="11111111"),
                    module.BINField(hash="00000012", type=module.BINType.LINK, data="33333333"),
                    module.BINField(hash="00000013", type=module.BINType.LINK, data="44444444"),
                    module.BINField(hash="00000014", type=module.BINType.LINK, data="22222222"),
                ],
            )
            parsed = SimpleNamespace(
                entries=[root_vfx, regular_entry],
                links=[
                    "data/characters/rengar/rengar.bin",
                    "data/characters/rengar/animations/skin0.bin",
                    "data/characters/rengar/old_base_ssw.bin",
                    "data/characters/rengar/old_allskins.bin",
                ],
                patches=[],
            )
            animation_entry = SimpleNamespace(hash="11111111", type="animation-class", data=[])
            old_base_vfx = [
                SimpleNamespace(hash="aaaa0001", type="vfx-class", data=[]),
                SimpleNamespace(hash="aaaa0002", type="vfx-class", data=[]),
            ]
            old_allskins_vfx = [
                SimpleNamespace(hash="bbbb0001", type="vfx-class", data=[]),
                SimpleNamespace(hash="bbbb0002", type="vfx-class", data=[]),
            ]
            texture_resource = SimpleNamespace(hash="33333333", type="texture-resource", data=[])
            contextual_action = SimpleNamespace(hash="44444444", type="contextual-action", data=[])
            future_object = SimpleNamespace(hash="55555555", type="future-invented-class", data=[])
            linked_bins = {
                "character-root": SimpleNamespace(entries=[], links=[], patches=[]),
                "animation": SimpleNamespace(entries=[animation_entry], links=[], patches=[]),
                "old-base": SimpleNamespace(entries=list(old_base_vfx), links=[], patches=[]),
                "old-allskins": SimpleNamespace(
                    entries=old_allskins_vfx + [
                        texture_resource, contextual_action, future_object
                    ],
                    links=[],
                    patches=[],
                ),
            }
            source_keys = {
                "data/characters/rengar/rengar.bin": "character-root",
                "data/characters/rengar/animations/skin0.bin": "animation",
                "data/characters/rengar/old_base_ssw.bin": "old-base",
                "data/characters/rengar/old_allskins.bin": "old-allskins",
            }
            output_bins = {}
            with (
                patch.object(bumpath.BINHasher, "raw_to_hex", return_value="vfx-class"),
                patch.object(
                    self.engine,
                    "_source_key",
                    side_effect=lambda path: source_keys.get(bumpath._relative_path(path)),
                ),
            ):
                split_path = self.engine._split_vfx_bin(
                    bin_path,
                    output,
                    bin_file=parsed,
                    linked_bin_files=linked_bins,
                    write=False,
                    output_bin_objects=output_bins,
                )
                reachable = self.engine._reachable_bin_keys(
                    ["root"],
                    {"root": parsed, **linked_bins},
                    {"root": output_bins[split_path]},
                )

            self.assertEqual(
                parsed.links,
                [
                    "data/characters/rengar/rengar.bin",
                    "data/characters/rengar/animations/skin0.bin",
                    "DATA/Characters/Rengar/Rengar_vfx_skin0.bin",
                ],
            )
            self.assertEqual(parsed.entries, [regular_entry])
            self.assertEqual(
                output_bins[split_path].entries,
                [
                    root_vfx, *old_base_vfx, *old_allskins_vfx,
                    texture_resource, contextual_action, future_object,
                ],
            )
            self.assertEqual(linked_bins["old-base"].entries, [])
            self.assertEqual(linked_bins["old-allskins"].entries, [])
            self.assertEqual(reachable, {"root", "animation"})

    def _build_linked_vfx_fixture(self, source, separate_support_bins=False):
        module = bumpath.pyRitoFile.bin
        vfx_type = module.BINHasher.raw_to_hex("vfxsystemdefinitiondata")
        skin_type = module.BINHasher.raw_to_hex("SkinCharacterDataProperties")
        animation_type = module.BINHasher.raw_to_hex("animationGraphData")
        texture_type = module.BINHasher.raw_to_hex("TextureResource")
        contextual_type = module.BINHasher.raw_to_hex("ContextualActionData")
        future_type = module.BINHasher.raw_to_hex("FutureInventedData")

        def entry(entry_hash, entry_type, fields=None):
            return module.BINEntry(hash=entry_hash, type=entry_type, data=list(fields or ()))

        def link_field(field_hash, target_hash):
            return module.BINField(
                hash=field_hash,
                type=module.BINType.LINK,
                data=target_hash,
            )

        paths = {
            "root": "data/characters/rengar/skins/skin0.bin",
            "character": "data/characters/rengar/rengar.bin",
            "animation": "data/characters/rengar/animations/skin0.bin",
            "old_base": "data/characters/rengar/old_base_ssw.bin",
            "old_allskins": "data/characters/rengar/old_allskins.bin",
            "texture": "data/characters/rengar/texture_resource.bin",
            "cac": "data/characters/rengar/contextual_action.bin",
            "future": "data/characters/rengar/future_resource.bin",
        }

        def write_bin(key, links, entries):
            path = os.path.join(source, *paths[key].split("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            module.BIN(
                signature="PROP",
                version=3,
                is_patch=False,
                links=links,
                entries=entries,
                patches=[],
            ).write(path)
            return path

        write_bin("character", [], [])
        write_bin("animation", [], [entry("11111111", animation_type)])
        old_base_entries = [entry(f"aaaa{i:04x}", vfx_type) for i in range(14)]
        write_bin("old_base", [], old_base_entries)
        old_allskins_entries = [entry(f"bbbb{i:04x}", vfx_type) for i in range(18)]
        if separate_support_bins:
            write_bin("texture", [], [entry("33333333", texture_type)])
            write_bin("cac", [], [entry("44444444", contextual_type)])
            write_bin("future", [], [entry("55555555", future_type)])
        else:
            old_allskins_entries.extend([
                entry("33333333", texture_type),
                entry("44444444", contextual_type),
                entry("55555555", future_type),
            ])
        write_bin("old_allskins", [], old_allskins_entries)

        skin_entry = entry(
            "22222222",
            skin_type,
            [
                link_field("00000011", "11111111"),
                link_field("00000013", "44444444"),
            ],
        )
        root_vfx_entry = entry(
            "22222223",
            vfx_type,
            [
                link_field("00000012", "33333333"),
                link_field("00000014", "55555555"),
            ],
        )
        write_bin(
            "root",
            [
                paths["character"],
                paths["animation"],
                paths["old_base"],
                paths["old_allskins"],
                *(
                    [paths["texture"], paths["cac"], paths["future"]]
                    if separate_support_bins else []
                ),
            ],
            [skin_entry, root_vfx_entry],
        )
        return paths, {
            "old_base_vfx_count": len(old_base_entries),
            "old_allskins_vfx_count": 18,
            "vfx_extra_count": 2 if separate_support_bins else 3,
        }

    def _run_linked_vfx_export(
        self, combine_linked, separate_support_bins=False, legacy_split_vfx=None
    ):
        module = bumpath.pyRitoFile.bin
        with tempfile.TemporaryDirectory() as source, tempfile.TemporaryDirectory() as output:
            paths, expected = self._build_linked_vfx_fixture(
                source, separate_support_bins=separate_support_bins
            )
            engine = bumpath.Bum()
            with patch.object(
                bumpath.WADHasher,
                "raw_to_hex",
                side_effect=lambda value: "key:" + bumpath._relative_path(value),
            ):
                engine.add_source_dirs([source])
            root_key = engine._source_key(paths["root"])
            engine.source_bins[root_key] = True

            with (
                patch.object(
                    bumpath.WADHasher,
                    "raw_to_hex",
                    side_effect=lambda value: "key:" + bumpath._relative_path(value),
                ),
                patch.object(bumpath.hash_helper.Storage, "read_all_hashes"),
                patch.object(bumpath.hash_helper.Storage, "free_all_hashes"),
                patch.object(bumpath.hash_helper.Storage, "hashtables", {
                    key: {} for key in bumpath.hash_helper.ALL_HASHES
                }),
            ):
                kwargs = {
                    "ignore_missing": True,
                    "combine_linked": combine_linked,
                    "keep_hash_cache": True,
                }
                if legacy_split_vfx is not None:
                    kwargs["split_vfx"] = legacy_split_vfx
                result = engine.bum(output, **kwargs)

            def output_path(key):
                return os.path.join(output, *paths[key].split("/"))

            root_output = module.BIN().read(output_path("root"))
            child_keys = ["animation", "old_base", "old_allskins"]
            if separate_support_bins:
                child_keys.extend(("texture", "cac", "future"))
            child_files = {
                key: os.path.exists(output_path(key))
                for key in child_keys
            }
            split_output = os.path.join(
                output, "data", "characters", "rengar", "rengar_vfx_skin0.bin"
            )
            vfx_output_exists = os.path.isfile(split_output)
            vfx_count = None
            vfx_entry_hashes = set()
            if vfx_output_exists:
                vfx_output = module.BIN().read(split_output)
                vfx_count = len(vfx_output.entries)
                vfx_entry_hashes = {
                    str(entry.hash).lower() for entry in vfx_output.entries
                }
            return {
                "result": result,
                "root_links": root_output.links,
                "root_entry_count": len(root_output.entries),
                "root_entry_hashes": {
                    entry.hash for entry in root_output.entries
                },
                "child_files": child_files,
                "vfx_output_exists": vfx_output_exists,
                "vfx_entry_count": vfx_count,
                "vfx_entry_hashes": vfx_entry_hashes,
                "expected_vfx_count": (
                    1
                    + expected["old_base_vfx_count"]
                    + expected["old_allskins_vfx_count"]
                    + expected["vfx_extra_count"]
                ),
            }

    def test_bumpath_split_vfx_extracts_linked_vfx_and_removes_empty_companions_end_to_end(self):
        result = self._run_linked_vfx_export(combine_linked=False)
        self.assertEqual(
            result["root_links"],
            [
                "data/characters/rengar/rengar.bin",
                "data/characters/rengar/animations/skin0.bin",
                "DATA/Characters/Rengar/Rengar_vfx_skin0.bin",
            ],
        )
        self.assertEqual(
            result["child_files"],
            {"animation": True, "old_base": False, "old_allskins": False},
        )
        self.assertTrue(result["vfx_output_exists"])
        self.assertEqual(result["vfx_entry_count"], result["expected_vfx_count"])
        self.assertEqual(result["root_entry_count"], 1)
        self.assertTrue(
            {"33333333", "44444444", "55555555"}.issubset(
                result["vfx_entry_hashes"]
            )
        )

    def test_bumpath_split_vfx_routes_whole_linked_bins_by_their_vfx_references(self):
        result = self._run_linked_vfx_export(
            combine_linked=False,
            separate_support_bins=True,
        )
        self.assertEqual(
            result["root_links"],
            [
                "data/characters/rengar/rengar.bin",
                "data/characters/rengar/animations/skin0.bin",
                "DATA/Characters/Rengar/Rengar_vfx_skin0.bin",
            ],
        )
        self.assertEqual(
            result["child_files"],
            {
                "animation": True,
                "old_base": False,
                "old_allskins": False,
                "texture": False,
                "cac": False,
                "future": False,
            },
        )
        self.assertTrue(result["vfx_output_exists"])
        self.assertEqual(result["vfx_entry_count"], result["expected_vfx_count"])
        self.assertEqual(result["root_entry_count"], 2)
        self.assertIn("44444444", result["root_entry_hashes"])
        self.assertNotIn("33333333", result["root_entry_hashes"])
        self.assertNotIn("55555555", result["root_entry_hashes"])
        self.assertTrue(
            {"33333333", "55555555"}.issubset(
                result["vfx_entry_hashes"]
            )
        )
        self.assertNotIn("44444444", result["vfx_entry_hashes"])

    def test_bumpath_combine_linked_moves_companions_into_root_and_disables_vfx_split(self):
        result = self._run_linked_vfx_export(
            combine_linked=True,
            legacy_split_vfx=False,
        )
        self.assertEqual(result["root_links"], ["data/characters/rengar/rengar.bin"])
        self.assertEqual(
            result["child_files"],
            {"animation": False, "old_base": False, "old_allskins": False},
        )
        self.assertFalse(result["vfx_output_exists"])
        self.assertEqual(result["root_entry_count"], 2 + 1 + 14 + 18 + 3)
        self.assertEqual(result["result"]["combined"], 3)
        self.assertEqual(result["result"]["vfx_split"], 0)

    def test_bumpath_combine_linked_ignores_legacy_split_true_setting(self):
        result = self._run_linked_vfx_export(
            combine_linked=True,
            legacy_split_vfx=True,
        )
        self.assertEqual(result["root_links"], ["data/characters/rengar/rengar.bin"])
        self.assertFalse(result["vfx_output_exists"])
        self.assertEqual(result["root_entry_count"], 2 + 1 + 14 + 18 + 3)
        self.assertEqual(result["result"]["vfx_split"], 0)

    def test_bumpath_split_vfx_cannot_be_disabled_when_combine_is_off(self):
        result = self._run_linked_vfx_export(
            combine_linked=False,
            legacy_split_vfx=False,
        )
        self.assertEqual(
            result["root_links"],
            [
                "data/characters/rengar/rengar.bin",
                "data/characters/rengar/animations/skin0.bin",
                "DATA/Characters/Rengar/Rengar_vfx_skin0.bin",
            ],
        )
        self.assertEqual(
            result["child_files"],
            {"animation": True, "old_base": False, "old_allskins": False},
        )
        self.assertTrue(result["vfx_output_exists"])
        self.assertEqual(result["vfx_entry_count"], result["expected_vfx_count"])
        self.assertEqual(result["result"]["vfx_split"], 1)

    def test_split_vfx_does_not_split_in_memory_bin_after_output_was_removed(self):
        with tempfile.TemporaryDirectory() as output:
            bin_path = os.path.join(
                output, "data", "characters", "rengar", "skins", "skin0.bin"
            )
            parsed = SimpleNamespace(entries=[SimpleNamespace(type="vfx")], links=[])
            with patch.object(bumpath, "_read_bin") as read_bin, patch.object(
                bumpath, "_write_bin"
            ) as write_bin:
                result = self.engine._split_vfx_bin(bin_path, output, bin_file=parsed)
            self.assertIsNone(result)
            read_bin.assert_not_called()
            write_bin.assert_not_called()


    def test_source_selector_groups_only_root_skin_bins_across_character_folders(self):
        with tempfile.TemporaryDirectory() as source:
            included = (
                "data/characters/rengar/skins/Skin0.bin",
                "data/characters/rengar_alt/skins/skin0.bin",
                "data/characters/rengar/skins/Skin2.bin",
            )
            indexed_but_not_selectable = (
                "data/characters/rengar/skins/shared.bin",
                "data/characters/rengar/rengar.bin",
                "data/characters/rengar/skins/effects/skin3.bin",
                "assets/characters/rengar/skins/skin4.bin",
            )
            for relative in included + indexed_but_not_selectable:
                full = os.path.join(source, *relative.split("/"))
                os.makedirs(os.path.dirname(full), exist_ok=True)
                with open(full, "wb") as handle:
                    handle.write(b"BIN")

            with patch.object(
                bumpath.WADHasher,
                "raw_to_hex",
                side_effect=lambda path: "key:" + path,
            ):
                self.engine.add_source_dirs([source])
                indexed_keys = {
                    bumpath.unify_path(relative)
                    for relative in indexed_but_not_selectable
                    if relative.endswith(".bin")
                    and not bumpath.is_character_bin(relative)
                }

            self.assertEqual(set(self.engine.source_skins), {0, 2})
            skin0_paths = {
                self.engine.source_files[key][1]
                for key in self.engine.source_skins[0]
            }
            self.assertEqual(skin0_paths, {
                "data/characters/rengar/skins/skin0.bin",
                "data/characters/rengar_alt/skins/skin0.bin",
            })
            self.assertEqual(
                self.engine.source_files[self.engine.source_skins[2][0]][1],
                "data/characters/rengar/skins/skin2.bin",
            )
            # Every non-champion-root BIN remains indexed for linked reads.
            self.assertTrue(indexed_keys.issubset(self.engine.source_bins))

    def test_worker_snapshot_exposes_skin_rows_not_every_bin(self):
        self.engine.source_skins = {
            0: ["root-skin0-a", "root-skin0-b"],
            2: ["root-skin2"],
        }
        self.engine.source_bins = {
            "root-skin0-a": False,
            "root-skin0-b": False,
            "root-skin2": False,
            "linked-only": False,
        }
        self.engine.source_files = {
            "root-skin0-a": ("a.bin", "data/characters/a/skins/skin0.bin"),
            "root-skin0-b": ("b.bin", "data/characters/b/skins/skin0.bin"),
            "root-skin2": ("c.bin", "data/characters/c/skins/skin2.bin"),
            "linked-only": ("shared.bin", "data/shared/shared.bin"),
        }
        snapshot = bumpath_worker._source_snapshot(self.engine)
        self.assertEqual(
            snapshot["source_skins"],
            [
                ("Skin0", ("root-skin0-a", "root-skin0-b"), False),
                ("Skin2", ("root-skin2",), False),
            ],
        )
        self.assertNotIn("source_bins", snapshot)

    def _make_test_bin(self, fields):
        module = bumpath.pyRitoFile.bin
        entry = module.BINEntry(
            hash="87654321",
            type="12345678",
            data=fields,
        )
        return module.BIN(
            version=3,
            links=[],
            entries=[entry],
            patches=[],
        ).write(None, raw=True)

    def test_bumpath_fast_bin_reader_skips_width_resolver_without_hash_fields(self):
        module = bumpath.pyRitoFile.bin
        raw = self._make_test_bin([
            module.BINField(
                hash="11111111",
                type=module.BINType.STRING,
                data="assets/characters/rengar/skins/body.skn",
            ),
            module.BINField(
                hash="22222222",
                type=module.BINType.FILE,
                data="0123456789abcdef",
            ),
        ])
        with patch.object(
            module,
            "resolve_object_body_hash_widths",
            side_effect=AssertionError("narrow object should not need width inference"),
        ):
            parsed = module.BIN().read(
                raw, raw=True, skip_ambiguous_entries=True,
                fast_hash_width=True,
            )
        self.assertEqual(len(parsed.entries), 1)
        self.assertEqual(
            parsed.entries[0].data[0].data,
            "assets/characters/rengar/skins/body.skn",
        )
        self.assertEqual(
            parsed.entries[0].data[1].data,
            "0123456789abcdef",
        )

    def test_bumpath_fast_bin_reader_falls_back_for_wide_hash_fields(self):
        module = bumpath.pyRitoFile.bin
        raw = self._make_test_bin([
            module.BINField(
                hash="11111111",
                type=module.BINType.MAP,
                key_type=module.BINType.STRING,
                value_type=module.BINType.HASH,
                data={"wide-hash": "0123456789abcdef"},
            ),
        ])
        original_resolver = module.resolve_object_body_hash_widths
        with patch.object(
            module,
            "resolve_object_body_hash_widths",
            wraps=original_resolver,
        ) as resolver:
            parsed = module.BIN().read(
                raw, raw=True, skip_ambiguous_entries=True,
                fast_hash_width=True,
            )
        resolver.assert_called_once()
        self.assertEqual(
            parsed.entries[0].data[0].data["wide-hash"],
            "0123456789abcdef",
        )

    def test_typed_hash_resolution_cache_reuses_successful_and_missing_results(self):
        path = "assets/characters/rengar/animations/run.anm"
        cache = {}
        raw_hash = "0123456789abcdef"
        with patch.object(
            bumpath.WADHasher, "hex_to_raw", return_value=path
        ) as resolver:
            first = bumpath._resolve_hashed_path(
                raw_hash, bumpath.BINType.FILE, {}, {}, cache
            )
            second = bumpath._resolve_hashed_path(
                raw_hash, bumpath.BINType.FILE, {}, {}, cache
            )
        self.assertEqual(first, path)
        self.assertEqual(second, path)
        resolver.assert_called_once()

        missing_hash = "fedcba9876543210"
        with patch.object(
            bumpath.WADHasher, "hex_to_raw", return_value=missing_hash
        ) as resolver:
            first = bumpath._resolve_hashed_path(
                missing_hash, bumpath.BINType.FILE, {}, {}, cache
            )
            second = bumpath._resolve_hashed_path(
                missing_hash, bumpath.BINType.FILE, {}, {}, cache
            )
        self.assertIsNone(first)
        self.assertIsNone(second)
        resolver.assert_called_once()


    def test_worker_refreshes_hash_configuration_and_invalidates_cached_scan_metadata(self):
        class FakeSetting:
            def __init__(self):
                self.refreshes = 0

            def init(self):
                self.refreshes += 1

        class FakeStorage:
            def __init__(self):
                self.free_count = 0

            def free_all_hashes(self):
                self.free_count += 1

        class FakeCustomHashes:
            local_dir = "custom-new"

            @staticmethod
            def _file_signature(paths):
                return tuple(paths)

        class FakeHashHelper:
            ALL_HASHES = ("hashes.binentries.txt",)

            def __init__(self):
                self.CDTBHashes = type("CDTB", (), {"local_dir": "cdtb-new"})()
                self.ExtractedHashes = type("Extracted", (), {"local_dir": "extracted-new"})()
                self.CustomHashes = FakeCustomHashes
                self.Storage = FakeStorage()
                self.init_count = 0

            def init(self):
                self.init_count += 1

        class FakeEngine:
            def __init__(self):
                self._scan_cache = {"stale": object()}
                self.entry_name = {"stale": "old name"}
                self.scanned_tree = {"stale": {}}
                self.linked_bins = {"stale": []}
                self._resolved_path_cache = {"stale": "old path"}

        setting = FakeSetting()
        hashes = FakeHashHelper()
        engine = FakeEngine()
        previous_state = {
            "directories": ("cdtb-old", "extracted-old", "custom-old"),
            "tables": (("old",),),
        }

        bumpath_worker._refresh_hash_configuration(
            engine, setting, hashes, previous_state
        )

        self.assertEqual(setting.refreshes, 1)
        self.assertEqual(hashes.init_count, 1)
        self.assertEqual(hashes.Storage.free_count, 1)
        self.assertEqual(engine._scan_cache, {})
        self.assertEqual(engine.entry_name, {})
        self.assertEqual(engine.scanned_tree, {})
        self.assertEqual(engine.linked_bins, {})
        self.assertIsNone(engine._resolved_path_cache)
        self.assertEqual(
            previous_state["directories"],
            tuple(
                os.path.normcase(os.path.abspath(path))
                for path in ("cdtb-new", "extracted-new", "custom-new")
            ),
        )


if __name__ == "__main__":
    unittest.main()
