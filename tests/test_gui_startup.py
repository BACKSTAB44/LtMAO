import ast
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def read_text(relative_path):
    return (ROOT / relative_path).read_text(encoding="utf-8")


def dotted_name(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = dotted_name(node.value)
        return f"{parent}.{node.attr}" if parent else node.attr
    return ""


def contains_call(node, expected_name):
    return any(
        isinstance(child, ast.Call) and dotted_name(child.func) == expected_name
        for child in ast.walk(node)
    )


class GuiStartupTests(unittest.TestCase):
    def test_start_bat_uses_bundled_pythonw_directly(self):
        start_bat = read_text("start.bat").strip()
        self.assertEqual(
            start_bat,
            r'start "" "%~dp0cpy\pythonw.exe" "%~dp0src\gui.py"',
        )

    def test_generated_shortcut_uses_the_same_direct_entrypoint(self):
        source = read_text("src/LtMAO/winLT.py")
        self.assertIn(
            "shortcut.Targetpath = os.path.abspath(pythonw_file)",
            source,
        )
        self.assertIn(
            """shortcut.Arguments = f'"{gui_file}"'""",
            source,
        )
        self.assertIn("shortcut.WorkingDirectory = ROOT_DIR", source)

    def test_settings_load_before_gui_and_hash_sync_is_deferred(self):
        tree = ast.parse(read_text("src/gui.py"))
        main_guard = next(
            node for node in tree.body
            if isinstance(node, ast.If)
            and isinstance(node.test, ast.Compare)
            and any(
                isinstance(part, ast.Constant) and part.value == "__main__"
                for part in node.test.comparators
            )
        )

        settings_index = next(
            index for index, statement in enumerate(main_guard.body)
            if contains_call(statement, "setting.init")
        )
        show_index = next(
            index for index, statement in enumerate(main_guard.body)
            if contains_call(statement, "qtGUI.show")
        )
        self.assertLess(settings_index, show_index)

        show_call = next(
            child for statement in main_guard.body
            for child in ast.walk(statement)
            if isinstance(child, ast.Call)
            and dotted_name(child.func) == "qtGUI.show"
        )
        callbacks = {keyword.arg: keyword.value for keyword in show_call.keywords}
        self.assertIsInstance(callbacks.get("after_first_paint"), ast.Name)
        self.assertEqual(callbacks["after_first_paint"].id, "start_hash_sync")

        self.assertFalse(any(
            isinstance(child, ast.Call)
            and dotted_name(child.func) == "start_hash_sync"
            for child in ast.walk(main_guard)
        ))

    def test_hash_parser_import_runs_inside_background_worker(self):
        tree = ast.parse(read_text("src/gui.py"))
        startup = next(
            node for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == "start_hash_sync"
        )
        worker = next(
            node for node in startup.body
            if isinstance(node, ast.FunctionDef) and node.name == "sync_hashes"
        )
        self.assertTrue(any(
            isinstance(node, ast.ImportFrom)
            and node.module == "LtMAO"
            and any(alias.name == "hash_helper" for alias in node.names)
            for node in worker.body
        ))

    def test_network_checks_wait_until_after_initial_render(self):
        tree = ast.parse(read_text("src/LtMAO/qtGUI/__init__.py"))
        after_shown = next(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name == "after_window_shown"
        )

        scheduled = set()
        for node in ast.walk(after_shown):
            if (
                isinstance(node, ast.Call)
                and dotted_name(node.func) == "QTimer.singleShot"
                and len(node.args) >= 2
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[1], ast.Name)
            ):
                scheduled.add((node.args[0].value, node.args[1].id))

        self.assertIn((0, "build_initial_page"), scheduled)
        self.assertIn((1500, "after_first_paint"), scheduled)
        self.assertIn((3000, "start_network_tasks"), scheduled)


if __name__ == "__main__":
    unittest.main()
