import unittest

from LtMAO.troygrade import convert_troy_text


class TroygradeModernRegressionTests(unittest.TestCase):
    """Regression coverage for the single modern conversion path."""
    def test_s6_rengar_bloodless_q_converts_with_main_pipeline(self):
        # Decoded source text from Rengar_Base_Q_Tar_Bloodless.troybin.
        # This exercises the source Vec3 p-scale values and their associated animation tables
        # through the one remaining, modern conversion pipeline.
        troy_text = """[blood_01]
e-life=0.15000000596046448
e-rate=1300.0
e-rotation1=1
e-rotation1-axis=0.0 0.0 1.0
e-rotation1P1=0.0 0.0
e-rotation1P2=1.0 10.0
e-rotation2=1
e-rotation2P1=0.0 0.0
e-rotation2P2=1.0 360.0
p-bindtoemitter=0.0 0.0
p-colorscale=1.0 1.0
p-colortype=1.0 3.0
p-drag=1.0 2.0 1.0
p-flexoffset=0.004999999888241291
p-frameRate=16
p-life=1
p-lifeP1=0.0 0.5
p-lifeP2=1.0 1.0
p-numframes=16
p-offset=0.0 0.0 0.0
p-postoffset=0.0 20.0 0.0
p-rgba="Rengar_Base_Z_Blood_RGBA.tga"
p-scale=15.0 15.0 15.0
p-scale1=0.0 1.0 6.0 1.0
p-scale2=0.5 1.0 1.0 1.0
p-scale3=1.0 1.0 1.0 1.0
p-scaleXP1=0.0 0.4
p-scaleXP2=1.0 1.2
p-startframe=0.0
p-texdiv=4.0 4.0
p-texture="Rengar_Base_Z_Blood_Black.tga"
p-vecalign=1
p-vel=0.0 500.0 0.0
p-velYP1=0.0 0.4
p-velYP2=1.0 1.5
rendermode=1

[blood_02]
e-life=0.3
e-linger=-1
e-rate=450.0
e-rotation1=1
e-rotation1-axis=0.0 0.0 1.0
e-rotation1P1=0.0 0.0
e-rotation1P2=1.0 10.0
e-rotation2=1
e-rotation2P1=0.0 0.0
e-rotation2P2=1.0 360.0
p-bindtoemitter=1.0 1.0
p-colorscale=1.0 1.0
p-colortype=1.0 3.0
p-drag=1.0 1.0 1.0
p-flexoffset=0.004999999888241291
p-frameRate=16
p-life=1
p-lifeP1=0.0 0.5
p-lifeP2=1.0 1.0
p-numframes=16
p-postoffset=0.0 20.0 0.0
p-rgba="Rengar_Base_Z_Blood_RGBA.tga"
p-scale=15.0 15.0 15.0
p-scale1=0.0 1.0 6.0 1.0
p-scale2=0.5 1.0 1.0 1.0
p-scale3=1.0 1.0 1.0 1.0
p-scaleXP1=0.0 0.4
p-scaleXP2=1.0 1.2
p-startframe=0.0
p-texdiv=4.0 4.0
p-texture="Rengar_Base_Z_Blood_Black.tga"
p-vecalign=1
p-vel=0.0 100.0 0.0
p-velYP1=0.0 0.4
p-velYP2=1.0 2.0
rendermode=1

[SlashBase]
e-life=0.15
e-local-orient=1
e-rate=80.0
p-backfaceon=1
p-flexoffset=0.004999999888241291
p-life=0.75
p-local-orient=0.0
p-mesh="Rengar_Base_Z_WeaponTrail.sco"
p-meshtex="Rengar_Base_Q_Tar_Bloodless.tga"
p-numframes=4
p-postoffset=0.0 50.0 0.0
p-quadrot=180.0 90.0 -90.0
p-quadrotYP1=0.0 1.0
p-quadrotYP2=1.0 -1.0
p-scale=300.0 50.0 100.0
p-scaleXP1=0.0 0.5
p-scaleXP2=1.0 1.5
p-scaleYP1=0.0 0.5
p-scaleYP2=1.0 1.5
p-shadow=0.0
p-simpleorient=1
p-startframe=1
p-texdiv=4.0 1.0
p-type=3
p-uvscroll-rgb=0.0 -1.5
p-xrgba1=0.0 1.0 1.0 1.0 1.0
p-xrgba2=0.5 1.0 1.0 1.0 1.0
p-xrgba3=1.0 1.0 1.0 1.0 0.0
p-xscale=2.0 2.0 1.0
rendermode=1

[System]
GroupPart1="SlashBase"
GroupPart1Type="complex"
GroupPart2="blood_01"
GroupPart2Type="Simple"
GroupPart3="blood_02"
GroupPart3Type="Simple"
PersistThruDeath=1
SimulateEveryFrame=1

[UNKNOWN_HASHES]
1092695370=1
1441258963=1
"""
        result = convert_troy_text(
            troy_text, "Rengar_Base_Q_Tar_Bloodless.troybin"
        )
        self.assertTrue(result)
        self.assertIn("birthScale", result)
        self.assertIn("objectPath", result)


    @staticmethod
    def _extract_group_block(text, marker):
        start = text.index(marker)
        opening = text.index("{", start)
        depth = 0
        for index in range(opening, len(text)):
            if text[index] == "{":
                depth += 1
            elif text[index] == "}":
                depth -= 1
                if depth == 0:
                    return text[opening:index + 1]
        raise AssertionError(f"Unclosed BIN group: {marker}")

    def test_scale_curve_uses_base_scale_and_p_suffixes_are_probability_tables(self):
        # Regression for Q_Tar: P1/P2 are probability-table values, while
        # numbered entries are the vector animation's time/value samples.
        troy_text = """[Q_Tar]
p-scale=15.0
p-scale1=0.0 1.0
p-scale2=0.5 1.0
p-scale3=1.0 1.0
p-scaleP1=0.0 0.4
p-scaleP2=1.0 1.2
p-quadrot=0.0 0.0 0.0
p-quadrotP1=0.0 0.25
p-rotvel=0.0 0.0 0.0
p-rotvelP1=0.0 0.5

[System]
GroupPart1="Q_Tar"
GroupPart1Type="Simple"
"""
        result = convert_troy_text(troy_text, "Rengar_Base_Q_Tar.troybin")

        scale = self._extract_group_block(
            result, "birthScale0: embed = ValueVector3"
        )
        self.assertIn("constantValue: vec3 = { 15, 15, 15 }", scale)
        self.assertIn("keyTimes: list[f32]", scale)
        self.assertIn("0.4", scale)
        self.assertIn("1.2", scale)
        times = self._extract_group_block(scale, "times: list[f32] =")
        self.assertEqual(times.strip("{}").strip(), "0")
        values = self._extract_group_block(scale, "values: list[vec3] =")
        self.assertIn("{ 15, 15, 15 }", values)

        rotation = self._extract_group_block(
            result, "birthRotation0: embed = ValueVector3"
        )
        self.assertIn("keyValues: list[f32]", rotation)
        self.assertIn("0.25", rotation)

        rotational_velocity = self._extract_group_block(
            result, "birthRotationalVelocity0: embed = ValueVector3"
        )
        self.assertIn("keyValues: list[f32]", rotational_velocity)
        self.assertIn("0.5", rotational_velocity)

    def test_dictionary_and_schema_properties_are_translated(self):
        troy_text = """[Base_Hunter]
e-life=1
e-rate=1
e-censor-modulate=0.1 0.2 0.3 0.4
e-uvscroll=0.1 0.2
e-uvscroll-mult=0.3 0.4
p-life=1
p-type=6
p-beammode=1
p-uvmode=1
MaterialOverride1BlendMode=1
MaterialOverride1Texture="Hunter_MaterialOverride.tga"

[Color_Hunter]
e-life=1
e-rate=1
p-life=1
p-uvmode=1

[Trail_Hunter]
e-life=1
e-rate=1
e-trail-smoothing=2
p-life=1
p-type=5

[Filtering_Hunter]
e-life=1
e-rate=1
p-life=1
ExcludeAttachmentType="turret nexus inhibitor"

[System]
GroupPart1="Base_Hunter"
GroupPart1Type="complex"
GroupPart2="Color_Hunter"
GroupPart2Type="complex"
GroupPart3="Trail_Hunter"
GroupPart3Type="complex"
GroupPart4="Filtering_Hunter"
GroupPart4Type="complex"
"""
        result = convert_troy_text(troy_text, "TroygradeSchemaRegression.troybin")

        self.assertIn("overrideBlendMode: u32 = 1", result)
        self.assertEqual(result.count("uvMode: u8 = 1"), 2)
        self.assertIn("censorModulateValue: vec4 = { 0.1, 0.2, 0.3, 0.4 }", result)
        self.assertIn("emitterUvScrollRate: vec2 = { 0.1, 0.2 }", result)
        self.assertIn("emitterUvScrollRateMult: vec2 = { 0.3, 0.4 }", result)
        self.assertIn("mMode: u8 = 1", result)
        self.assertIn("mSmoothingMode: u8 = 2", result)
        self.assertIn("excludedAttachmentTypes: list[string]", result)
        self.assertNotIn("unable to translate", result.lower())


    def test_empty_emitter_placeholders_are_skipped(self):
        from LtMAO.troygrade.converter.update_emitters import update_emitters

        result = update_emitters([
            {
                "name": "EmptyPlaceholder",
                "properties": [],
                "order": 0,
                "isSimple": False,
            }
        ])
        self.assertEqual(result, [])


if __name__ == "__main__":
    unittest.main()
