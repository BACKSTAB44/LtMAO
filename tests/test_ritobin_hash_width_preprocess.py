import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from LtMAO import ritobin_text


class BareHash64AnnotationTests(unittest.TestCase):
    def test_unannotated_scalar_hash64_is_marked_u64(self):
        source = "name: hash = 0xb9ec0b278d7000ab\n"

        converted, count = ritobin_text.annotate_hash64_types(source)

        self.assertEqual(
            converted,
            "name: hash[u64] = 0xb9ec0b278d7000ab\n",
        )
        self.assertEqual(count, 1)

    def test_hash32_remains_unannotated(self):
        source = "name: hash = 0xb9ec0b27\n"

        converted, count = ritobin_text.annotate_hash64_types(source)

        self.assertEqual(converted, source)
        self.assertEqual(count, 0)

    def test_explicit_hash_widths_and_file_fields_are_untouched(self):
        source = (
            "wide: hash[u64] = 0xb9ec0b278d7000ab\n"
            "narrow: hash[u32] = 0xb9ec0b278d7000ab\n"
            "path: file = 0xb9ec0b278d7000ab\n"
        )

        converted, count = ritobin_text.annotate_hash64_types(source)

        self.assertEqual(converted, source)
        self.assertEqual(count, 0)

    def test_quoted_values_and_comments_are_not_mistaken_for_numeric_hashes(self):
        source = (
            'name: hash = "b9ec0b278d7000ab"\n'
            'note: string = "text" # 0xb9ec0b278d7000ab\n'
        )

        converted, count = ritobin_text.annotate_hash64_types(source)

        self.assertEqual(converted, source)
        self.assertEqual(count, 0)

    def test_list_and_option_hash_elements_are_annotated(self):
        source = (
            "values: list[hash] = {\n"
            "    0xb9ec0b278d7000ab\n"
            "}\n"
            "optional: option[hash] = {\n"
            "    0x0123456789abcdef\n"
            "}\n"
        )

        converted, count = ritobin_text.annotate_hash64_types(source)

        self.assertEqual(
            converted,
            (
                "values: list[hash[u64]] = {\n"
                "    0xb9ec0b278d7000ab\n"
                "}\n"
                "optional: option[hash[u64]] = {\n"
                "    0x0123456789abcdef\n"
                "}\n"
            ),
        )
        self.assertEqual(count, 2)

    def test_map_hash_key_and_value_widths_are_inferred_independently(self):
        source = (
            "mapping: map[hash,hash] = {\n"
            "    0xb9ec0b278d7000ab = 0x01234567\n"
            "    0x76543210 = 0xfedcba9876543210\n"
            "}\n"
        )

        converted, count = ritobin_text.annotate_hash64_types(source)

        self.assertEqual(
            converted,
            (
                "mapping: map[hash[u64],hash[u64]] = {\n"
                "    0xb9ec0b278d7000ab = 0x01234567\n"
                "    0x76543210 = 0xfedcba9876543210\n"
                "}\n"
            ),
        )
        self.assertEqual(count, 1)

    def test_nested_struct_hashes_do_not_change_outer_list_element_type(self):
        source = (
            "items: list[embed] = {\n"
            "    0x12345678 {\n"
            "        name: hash = 0xb9ec0b278d7000ab\n"
            "    }\n"
            "}\n"
        )

        converted, count = ritobin_text.annotate_hash64_types(source)

        self.assertEqual(
            converted,
            (
                "items: list[embed] = {\n"
                "    0x12345678 {\n"
                "        name: hash[u64] = 0xb9ec0b278d7000ab\n"
                "    }\n"
                "}\n"
            ),
        )
        self.assertEqual(count, 1)

    def test_temporary_conversion_uses_rewritten_copy_and_keeps_source_unchanged(self):
        source_text = (
            "0x12345678 = TestClass {\n"
            "    name: hash = 0xb9ec0b278d7000ab\n"
            "}\n"
        )
        with tempfile.TemporaryDirectory() as directory:
            input_path = Path(directory) / "test.py"
            input_path.write_text(source_text, encoding="utf-8")

            effective_path, temporary_path, count = (
                ritobin_text.make_temporary_conversion_input(str(input_path))
            )
            try:
                self.assertIsNotNone(temporary_path)
                self.assertEqual(effective_path, temporary_path)
                self.assertEqual(count, 1)
                self.assertEqual(input_path.read_text(encoding="utf-8"), source_text)
                self.assertIn(
                    "name: hash[u64] = 0xb9ec0b278d7000ab",
                    Path(effective_path).read_text(encoding="utf-8"),
                )
            finally:
                if temporary_path and os.path.exists(temporary_path):
                    os.remove(temporary_path)


if __name__ == "__main__":
    unittest.main()
