"""
Property name dictionary generators.
Direct port of TroybinConverter/dictionary.jsx from _bundle.cjs lines 31-557.
Generates all possible troybin property names for hash resolution.
"""

FIELD_VARS = 10
GPART_VARS = 50
MAT_VARS = 5
RAND_VARS = 10
COLOR_VARS = 25
ROT_VARS = 20


def flex(args):
    result = []
    for name in args:
        result.append(f"{name}_flex")
        for j in range(4):
            result.append(f"{name}_flex{j}")
    return result


def color(mods, args):
    result = list(args)
    for arg in args:
        for j in range(COLOR_VARS):
            result.append(f"{arg}{j}")
        for mod in mods:
            result.append(f"{arg}{mod}P")
            for l in range(COLOR_VARS):
                result.append(f"{arg}{mod}P{l}")
    return result


def rand(mods, args):
    result = list(args)
    for arg in args:
        for j in range(RAND_VARS):
            result.append(f"{arg}{j}")
        for mod in mods:
            result.append(f"{arg}{mod}P")
            for l in range(RAND_VARS):
                result.append(f"{arg}{mod}P{l}")
    return result


def flex_float(args):
    result = []
    for name in args:
        result.append(name)
        result.append(f"{name}_flex")
        for j in range(4):
            result.append(f"{name}_flex{j}")
    return result


def rand_color_amount(args):
    return color(["R", "G", "B", "A"], args)


def rand_float(args):
    return rand(["X", ""], args)


def rand_vec2(args):
    return rand(["X", "Y"], args)


def rand_vec3(args):
    return rand(["X", "Y", "Z"], args)


def rand_color(args):
    return rand(["R", "G", "B", "A"], args)


def flex_rand_float(args):
    return rand_float(flex(args))


def flex_rand_vec2(args):
    return rand_vec2(flex(args))


def flex_rand_vec3(args):
    return rand_vec3(flex(args))


# ── Name lists ───────────────────────────────────────────────────────────────

MATERIAL_NAMES = [
    "MaterialOverrideTransMap", "MaterialOverrideTransSource", "p-trans-sample",
    "MaterialOverride%PLACEHOLDER%BlendMode", "MaterialOverride%PLACEHOLDER%GlossTexture",
    "MaterialOverride%PLACEHOLDER%EmissiveTexture", "MaterialOverride%PLACEHOLDER%FixedAlphaScrolling",
    "MaterialOverride%PLACEHOLDER%Priority", "MaterialOverride%PLACEHOLDER%RenderingMode",
    "MaterialOverride%PLACEHOLDER%SubMesh", "MaterialOverride%PLACEHOLDER%Texture",
    "MaterialOverride%PLACEHOLDER%UVScroll",
]

PART_FLUID_NAMES = ["fluid-params"]
PART_GROUP_NAMES = ["GroupPart%PLACEHOLDER%"]
PART_FIELD_NAMES = [
    "field-accel-%PLACEHOLDER%", "field-attract-%PLACEHOLDER%",
    "field-drag-%PLACEHOLDER%", "field-noise-%PLACEHOLDER%",
    "field-orbit-%PLACEHOLDER%",
]

SYSTEM_NAMES = [
    "AudioFlexValueParameterName", "AudioParameterFlexID", "build-up-time",
    "group-vis", "group-scale-cap",
    "GroupPart%PLACEHOLDER%", "GroupPart%PLACEHOLDER%Type", "GroupPart%PLACEHOLDER%Importance",
    "Override-Offset%PLACEHOLDER%", "Override-Rotation%PLACEHOLDER%", "Override-Scale%PLACEHOLDER%",
    "KeepOrientationAfterSpellCast", "PersistThruDeath", "PersistThruRevive",
    "SelfIllumination", "SimulateEveryFrame", "SimulateOncePerFrame", "SimulateWhileOffScreen",
    "SoundEndsOnEmitterEnd", "SoundOnCreate", "SoundPersistent", "SoundsPlayWhileOffScreen",
    "VoiceOverOnCreate", "VoiceOverPersistent",
]

GROUP_NAMES = [
    "ExcludeAttachmentType", "KeywordsExcluded", "KeywordsIncluded", "KeywordsRequired",
    "Particle-ScaleAlongMovementVector", "SoundOnCreate", "SoundPersistent",
    "VoiceOverOnCreate", "VoiceOverPersistent", "dont-scroll-alpha-UV",
    "e-active", "e-alpharef", "e-beam-segments", "e-censor-policy", "e-disabled",
    "e-life", "e-life-scale", "e-linger", "e-local-orient", "e-period",
    "e-shape-name", "e-shape-scale", "e-shape-use-normal-for-birth",
    "e-soft-in-depth", "e-soft-out-depth", "e-soft-in-depth-delta", "e-soft-out-depth-delta",
    "e-timeoffset", "e-trail-cutoff", "e-trail-smoothing", "e-uvscroll", "e-uvscroll-mult",
    "flag-brighter-in-fow", "flag-disable-z", "flag-disable-y", "flag-groundlayer",
    "flag-ground-layer", "flag-force-animated-mesh-z-write", "flag-projected",
    "p-alphaslicerange", "p-animation", "p-backfaceon", "p-beammode", "p-bindtoemitter",
    "p-coloroffset", "p-colorscale", "p-colortype", "p-distortion-mode", "p-distortion-power",
    "p-falloff-texture", "p-fixedorbit", "p-fixedorbittype", "p-flexoffset", "p-flexscale",
    "p-followterrain", "p-frameRate", "p-frameRate-mult", "p-fresnel",
    "p-life-scale", "p-life-scale-offset", "p-life-scale-symX", "p-life-scale-symY", "p-life-scale-symZ",
    "p-linger", "p-local-orient", "p-lockedtoemitter", "p-mesh", "p-meshtex", "p-meshtex-mult",
    "p-normal-map", "p-numframes", "p-numframes-mult", "p-offsetbyheight", "p-offsetbyradius",
    "p-orientation", "p-projection-fading", "p-projection-y-range",
    "p-randomstartframe", "p-randomstartframe-mult",
    "p-reflection-fresnel", "p-reflection-map",
    "p-reflection-opacity-direct", "p-reflection-opacity-glancing",
    "p-rgba", "p-scalebias", "p-scalebyheight", "p-scalebyradius", "p-scaleupfromorigin",
    "p-shadow", "p-simpleorient", "p-skeleton", "p-skin",
    "p-startframe", "p-startframe-mult", "p-texdiv", "p-texdiv-mult",
    "p-texture", "p-texture-mode", "p-texture-mult", "p-texture-mult-mode", "p-texture-pixelate",
    "p-trailmode", "p-type", "p-uvmode", "p-uvparallax-scale",
    "p-uvscroll-alpha-mult", "p-uvscroll-no-alpha",
    "p-uvscroll-rgb", "p-uvscroll-rgb-clamp", "p-uvscroll-rgb-clamp-mult",
    "p-vec-velocity-minscale", "p-vec-velocity-scale", "p-vecalign", "p-xquadrot-on",
    "pass", "rendermode", "single-particle", "submesh-list", "teamcolor-correction", "uniformscale",
    "ChildParticleName", "ChildSpawnAtBone", "ChildEmitOnDeath", "p-childProb",
    "ChildParticleName%PLACEHOLDER%", "ChildSpawnAtBone%PLACEHOLDER%", "ChildEmitOnDeath%PLACEHOLDER%",
    "p-rgbaX%PLACEHOLDER%", "e-rgbaX%PLACEHOLDER%",
]

FLUID_NAMES = [
    "f-accel", "f-buoyancy", "f-denseforce", "f-diffusion", "f-dissipation",
    "f-life", "f-initdensity", "f-movement-x", "f-movement-y", "f-viscosity",
    "f-startkick", "f-rate", "f-rendersize",
    "f-jetdir%PLACEHOLDER%", "f-jetdirdiff%PLACEHOLDER%",
    "f-jetpos%PLACEHOLDER%", "f-jetspeed%PLACEHOLDER%",
]

FIELD_NAMES_BASE = ["f-localspace", "f-axisfrac"]


# ── Generate list (handles %PLACEHOLDER% expansion) ─────────────────────────

def generate_list(arrays, starts, ends):
    """
    Generate expanded name lists. Handles both single arrays and lists of arrays.
    arrays: list or list of lists
    starts/ends: int/None or list of int/None
    """
    result = []

    if isinstance(starts, list):
        for i, arr in enumerate(arrays):
            s = starts[i]
            e = ends[i]
            for item in arr:
                if s is not None and e is not None and "%PLACEHOLDER%" in item:
                    for k in range(s, e):
                        result.append(item.replace("%PLACEHOLDER%", str(k)))
                else:
                    result.append(item)
    else:
        for item in arrays:
            if starts is not None and ends is not None and "%PLACEHOLDER%" in item:
                for k in range(starts, ends):
                    result.append(item.replace("%PLACEHOLDER%", str(k)))
            else:
                result.append(item)

    return result


# ── Dictionary entry generators ──────────────────────────────────────────────

def get_part_group_names():
    return generate_list(PART_GROUP_NAMES, 0, GPART_VARS)


def get_part_field_names():
    return generate_list(PART_FIELD_NAMES, 1, FIELD_VARS)


def get_part_fluid_names():
    return list(PART_FLUID_NAMES)


def get_system_names():
    return generate_list(
        [SYSTEM_NAMES, MATERIAL_NAMES],
        [0, 0],
        [GPART_VARS, MAT_VARS]
    )


def get_group_names():
    return generate_list(
        [
            GROUP_NAMES,
            MATERIAL_NAMES,
            rand_color_amount(["e-rgba", "p-xrgba"]),
            flex_float(["p-scale", "p-scaleEmitOffset"]),
            flex_rand_float(["e-rate", "p-life", "p-rotvel"]),
            flex_rand_vec2(["e-uvoffset"]),
            flex_rand_vec3(["p-offset", "p-postoffset", "p-vel"]),
            rand_color(["e-censor-modulate", "p-fresnel-color", "p-reflection-fresnel-color"]),
            rand_float([
                "e-color-modulate", "e-framerate", "p-bindtoemitter", "p-life",
                "p-quadrot", "p-rotvel", "p-scale", "p-xquadrot", "p-xscale", "e-rate",
            ]),
            rand_vec2([
                "e-ratebyvel", "e-uvoffset", "e-uvoffset-mult",
                "p-uvscroll-rgb", "p-uvscroll-rgb-mult",
            ]),
            rand_vec3([
                "Emitter-BirthRotationalAcceleration", "Particle-Acceleration",
                "Particle-Drag", "Particle-Velocity", "e-tilesize",
                "p-accel", "p-drag", "p-offset", "p-orbitvel", "p-postoffset",
                "p-quadrot", "p-rotvel", "p-scale", "p-vel", "p-worldaccel",
                "p-xquadrot", "p-xrgba-beam-bind-distance", "p-xscale",
            ]),
            rand_float(generate_list(["e-rotation%PLACEHOLDER%"], 0, ROT_VARS)),
            ["e-rotation%PLACEHOLDER%-axis"],
            PART_FIELD_NAMES,
            PART_FLUID_NAMES,
        ],
        [0, 0, None, None, None, None, None, None, None, None, None, None, 0, 1, None],
        [10, MAT_VARS, None, None, None, None, None, None, None, None, None, None, ROT_VARS, FIELD_VARS, None],
    )


def get_field_names():
    return generate_list(
        [
            FIELD_NAMES_BASE,
            rand_float(["f-accel", "f-drag", "f-freq", "f-frequency", "f-period", "f-radius", "f-veldelta"]),
            rand_vec3(["f-accel", "f-direction", "f-pos", "f-axisfrac"]),
        ],
        [None, None, None],
        [None, None, None],
    )


def get_fluid_names():
    return generate_list(FLUID_NAMES, 0, 4)


# ── Known emitter section names for orphaned-hash recovery ────────────────
# Derived from section headers in the S6-Troybins .TROY reference corpus.
# These names are used only as a fallback when the System GroupPart list does
# not include a section. The property names themselves still come exclusively
# from the normal Troygrade dictionary above.
KNOWN_SECTION_NAMES = (
    "AS_Mesh_ADD", "AS_Mesh_ADD_Hunter", "AS_Mesh_Sub", "AS_Mesh_Sub_Hunter",
    "Avatar", "Base", "Base_Hunter", "Base_Ult", "Blade_Mesh_Flame",
    "Blade_Mesh_Flame_Dark", "Blue_Flames_Parent", "Blue_Glow", "Blue_Glow_Sub",
    "BlueSpikes_Add", "Bola", "Bola_Hunter", "Claw_Glow_Hunter", "Claw_Sub",
    "Color_Hunter", "Drag", "Dust_Trail", "Eye", "Eye_Glow", "Glows",
    "Grass_01", "Gravity", "GroundRing", "Heart", "HeartAdd", "HitFlash",
    "HitFlashFast", "HitFlashFast_Hunter", "HitFlash_Hunter", "HitSlash",
    "HitSlash_Hunter", "Model_Flash", "Net", "Net_Hunter", "Ring", "Ring_FX",
    "ShellDistort", "ShellRing", "ShellRing_Add_Hunter", "ShellRing_Hunter",
    "ShellRing_Hunter_Sub", "ShellRing_Sub", "ShellRing_Sub_Hunter",
    "ShellRing_ULT", "ShellRing_ULT_Add", "ShellRing_ULT_Add_Hunter",
    "ShadowWispsAdd", "ShadowWispsVert", "Skin01", "Skin02", "Skin02_Ult",
    "Slash", "SlashAdd", "SlashAdd_Hunter", "SlashBase", "SlashBase_Hunter",
    "Slash_Dark", "Slash_Hunter", "SlashSkin02", "SlashSkin02_Hunter", "Type11_Hunter",
    "Stealth_Swirls", "Stealth_Swirls_Add", "Sword_Hunter", "Sword_Sub",
    "Veins_Add", "Zap", "Zap_Add", "base", "base_Hunter", "blood_01",
    "blood_02", "blood_drops", "cursebandages", "cursebandages_Hunter",
    "dustdrag", "empty", "flash", "fluid", "healspark", "ring", "soft",
    "speedlines", "trail_add", "trail_add_Hunter", "trail_dark",
    "trail_dark_Hunter", "yikes", "yikes2",
)


# Exact section/property pairs recovered by recomputing hashes from the named
# properties in the S6-Troybins reference corpus (112 .TROY files). This is a
# fallback catalogue, not a replacement for the general property dictionaries.
KNOWN_SECTION_PROPERTIES = {
    "Drag": (
        "f-radius", "f-drag",
    ),
    "Base_Hunter": (
        "e-life", "e-rate", "p-life", "p-rgba", "p-scale", "p-texture",
        "p-type", "single-particle", "e-local-orient", "p-bindtoemitter",
        "p-simpleorient", "rendermode", "p-quadrot", "p-quadrotZP1",
        "p-quadrotZP2", "p-xscale1", "p-xscale2", "p-xscale3", "p-xscale4",
    ),
    "ShadowWispsVert": (
        "e-rate", "e-rotation1", "e-rotation1-axis", "e-rotation1P1",
        "e-rotation1P2", "p-bindtoemitter", "p-bindtoemitter1",
        "p-bindtoemitter2", "p-drag", "p-life", "p-lifeP1", "p-lifeP2",
        "p-linger", "p-numframes", "p-offset", "p-orbitvel",
        "p-orbitvelYP1", "p-orbitvelYP2", "p-randomstartframe",
        "p-rotvel", "p-rotvelXP1", "p-rotvelXP2", "p-scale",
        "p-scaleXP1", "p-scaleXP2", "p-texdiv", "p-texture",
        "p-xrgba", "p-xscale1", "p-xscale2", "pass", "rendermode",
        "uniformscale",
    ),
    "Glows": (
        "MaterialOverride1Priority", "MaterialOverride1Texture",
        "MaterialOverrideTransMap", "e-life", "p-colorscale",
        "p-colortype", "p-life", "p-linger", "p-rgba",
        "p-trans-sample", "rendermode",
    ),
}
