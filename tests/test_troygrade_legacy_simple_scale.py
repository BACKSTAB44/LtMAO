import unittest

from LtMAO.troygrade import convert_legacy_text


class LegacySimpleScaleRegressionTests(unittest.TestCase):
    def test_vector_backed_scale_table_converts_in_legacy_mode(self):
        # Legacy mappings collapse the source Vec3 birthScale to a scalar
        # ValueFloat. Its timesTable must use the same selected component.
        troy_text = """[blood_01]
p-scale=15.0 15.0 15.0
p-scale1=0.0 1.0 6.0 1.0
p-scale2=0.5 1.0 1.0 1.0
p-scale3=1.0 1.0 1.0 1.0

[System]
GroupPart1="blood_01"
GroupPart1Type="Simple"
"""
        result = convert_legacy_text(troy_text, "LegacyScaleRegression.troybin")
        self.assertTrue(result)
        self.assertIn("birthScale", result)


if __name__ == "__main__":
    unittest.main()
