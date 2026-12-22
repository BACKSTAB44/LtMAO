import unittest

from LtMAO.troygrade import convert_legacy_text


class LegacySimpleScaleRegressionTests(unittest.TestCase):
    def test_s6_rengar_bloodless_q_converts_in_legacy_mode(self):
        # Decoded source text from Rengar_Base_Q_Tar_Bloodless.troybin.
        # This exercises the legacy scalar birthScale mapping alongside the
        # original Vec3 p-scale values and their three animation-table rows.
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
        result = convert_legacy_text(
            troy_text, "Rengar_Base_Q_Tar_Bloodless.troybin"
        )
        self.assertTrue(result)
        self.assertIn("birthScale", result)
        self.assertNotIn("objectPath", result)


if __name__ == "__main__":
    unittest.main()
