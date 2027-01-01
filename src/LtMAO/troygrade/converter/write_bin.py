"""
Stage 5b: WriteBin — writes ritobin text output.
Direct port of WriteBin from _bundle.cjs lines 13729-14400.
"""


def _sp(n):
    return "    " * n


def _fmt_num(v):
    """Format a number: strip .0 for integers, lowercase booleans."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float) and v == int(v) and abs(v) < 1e15:
        return str(int(v))
    if v is None:
        return "0"
    return str(v)


def _get_value(member):
    if member is None or member.get("value") is None:
        return ""
    val = member["value"]
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, list):
        return "{ " + ", ".join(_fmt_num(v) for v in val) + " }"
    if isinstance(val, float) and val == int(val) and abs(val) < 1e15:
        return str(int(val))
    return str(val)


def _bg(prop):
    bg = prop.get("binGroup")
    return bg if isinstance(bg, dict) else {}


def _write_constant_value(prop, sp, is_mult=True, value_only=False):
    members = prop.get("members", []) if is_mult else (prop if isinstance(prop, list) else [prop])
    result = []
    return_const = ""

    for i, member in enumerate(members):
        cv = _get_value(member)
        if i == 0:
            return_const = cv
        dv = member.get("defaultValue")
        if str(cv) != str(dv):
            if value_only:
                result.append(f"{_sp(sp)}{cv}\r\n")
            else:
                pn = member.get("binPropertyName", "")
                pt = member.get("binPropertyType", "")
                if pn and pt:
                    result.append(f"{_sp(sp)}{pn}: {pt} = {cv}\r\n")

    return return_const, result


def _write_prob_table(entries, sp, prop_type="f32"):
    """Write a single VfxProbabilityTableData block."""
    result = []
    result.append(f"{_sp(sp)}VfxProbabilityTableData {{\r\n")
    result.append(f"{_sp(sp+1)}keyTimes: list[f32] = {{\r\n")
    for pt in entries:
        v = pt.get("value", [0])
        result.append(f"{_sp(sp+2)}{_fmt_num(v[0]) if isinstance(v, list) else _fmt_num(v)}\r\n")
    result.append(f"{_sp(sp+1)}}}\r\n")
    result.append(f"{_sp(sp+1)}keyValues: list[{prop_type}] = {{\r\n")
    for pt in entries:
        v = pt.get("value", [0, 0])
        if isinstance(v, list):
            if len(v) >= 2:
                val = v[1]
                # Check if val itself is an array (shouldn't be for scalar)
                if isinstance(val, list):
                    result.append(f"{_sp(sp+2)}{{ {', '.join(str(x) for x in val)} }}\r\n")
                else:
                    result.append(f"{_sp(sp+2)}{_fmt_num(val)}\r\n")
            else:
                result.append(f"{_sp(sp+2)}{v[0]}\r\n")
        else:
            result.append(f"{_sp(sp+2)}{v}\r\n")
    result.append(f"{_sp(sp+1)}}}\r\n")
    result.append(f"{_sp(sp)}}}\r\n")
    return result


def _write_dynamics(const_value, prop, prob_x, prob_y, prob_z, prob_a,
                    sp, times_t, times_simple, write_empty=True):
    result = []

    if prob_x or prob_y or prob_z or prob_a:
        dyn_type = ""
        for lst in [prob_x, prob_y, prob_z, prob_a]:
            if lst:
                dyn_type = lst[0].get("binGroupType", "")
                break
        result.append(f"{_sp(sp)}dynamics: {dyn_type} {{\r\n")
        result.append(f"{_sp(sp+1)}probabilityTables: list[pointer] = {{\r\n")

        # Determine which axes can have entries based on property type
        members_list = prop.get("members", [{}])
        prop_type = _bg(members_list[0]).get("propertyType", "") if members_list else ""
        # Vec3 has X/Y/Z, Color has X/Y/Z/A, Float has X only
        is_vec3 = "Vector3" in prop_type or "vec3" in (members_list[0].get("binPropertyType", "") if members_list else "")
        is_color = "Color" in prop_type
        can_y = is_vec3 or is_color or prob_y
        can_z = is_vec3 or is_color or prob_z
        can_a = is_color or prob_a

        for axis_data, can_have in [(prob_x, True), (prob_y, can_y), (prob_z, can_z), (prob_a, can_a)]:
            if axis_data:
                pt = axis_data[0].get("binPropertyType", "f32")
                result.extend(_write_prob_table(axis_data, sp + 2, pt))
            elif can_have and write_empty:
                result.append(f"{_sp(sp+2)}VfxProbabilityTableData {{}}\r\n")

        result.append(f"{_sp(sp+1)}}}\r\n")
    else:
        tt_type = ""
        if times_simple:
            tt_type = times_simple[0].get("binGroupType", "pointer = VfxAnimatedVector3fVariableData")
        if times_t:
            tt_type = times_t[0].get("binGroupType", tt_type)
        if not tt_type:
            tt_type = "pointer = VfxAnimatedVector3fVariableData"
        result.append(f"{_sp(sp)}dynamics: {tt_type} {{\r\n")

    # Times
    result.append(f"{_sp(sp+1)}times: list[f32] = {{\r\n")

    if times_t or times_simple:
        tt_entries = times_t if times_t else times_simple

        # A constant animation curve needs only its t=0 sample. Keep all keys
        # when any sample changes, so real animation curves remain untouched.
        if len(tt_entries) > 1:
            first = tt_entries[0].get("value", [0])
            if isinstance(first, (list, tuple)) and len(first) > 1 and first[0] == 0:
                first_payload = list(first[1:])
                if all(
                    isinstance(entry.get("value"), (list, tuple))
                    and list(entry["value"][1:]) == first_payload
                    for entry in tt_entries[1:]
                ):
                    tt_entries = tt_entries[:1]

        for t in tt_entries:
            v = t.get("value", [0])
            result.append(f"{_sp(sp+2)}{_fmt_num(v[0]) if isinstance(v, list) else _fmt_num(v)}\r\n")
        result.append(f"{_sp(sp+1)}}}\r\n")

        vtype = tt_entries[0].get("binPropertyType", "f32")
        result.append(f"{_sp(sp+1)}values: list[{vtype}] = {{\r\n")
        for t in tt_entries:
            v = t.get("value", [0])
            if isinstance(v, list):
                if len(v) == 5:
                    result.append(f"{_sp(sp+2)}{{ {_fmt_num(v[1])}, {_fmt_num(v[2])}, {_fmt_num(v[3])}, {_fmt_num(v[4])} }}\r\n")
                elif len(v) == 4:
                    result.append(f"{_sp(sp+2)}{{ {_fmt_num(v[1])}, {_fmt_num(v[2])}, {_fmt_num(v[3])} }}\r\n")
                elif len(v) == 3:
                    result.append(f"{_sp(sp+2)}{{ {_fmt_num(v[1])}, {_fmt_num(v[2])} }}\r\n")
                elif len(v) >= 2:
                    result.append(f"{_sp(sp+2)}{_fmt_num(v[1])}\r\n")
                else:
                    result.append(f"{_sp(sp+2)}{v[0]}\r\n")
            else:
                result.append(f"{_sp(sp+2)}{v}\r\n")
        result.append(f"{_sp(sp+1)}}}\r\n")
        result.append(f"{_sp(sp)}}}\r\n")
    else:
        # Default: single time=0, single value=const
        const_entry = next((m for m in prop.get("members", [])
                           if m.get("binPropertyName") == "constantValue"), None)
        ctype = const_entry.get("binPropertyType", "f32") if const_entry else \
                prop.get("members", [{}])[0].get("binPropertyType", "f32") if prop.get("members") else "f32"

        result.append(f"{_sp(sp+2)}0\r\n")
        result.append(f"{_sp(sp+1)}}}\r\n")
        result.append(f"{_sp(sp+1)}values: list[{ctype}] = {{\r\n")
        result.append(f"{_sp(sp+2)}{const_value}\r\n")
        result.append(f"{_sp(sp+1)}}}\r\n")
        result.append(f"{_sp(sp)}}}\r\n")

    return result


def _write_property(prop, sp):
    """Write a single bin property group."""
    result = []
    force_dynamics = prop.get("name") == "worldAcceleration"

    const_vals = []
    prob_x, prob_y, prob_z, prob_a = [], [], [], []
    times_t, times_simple = [], []

    for member in prop.get("members", []):
        ptype = member.get("binPropertyName", "")
        if ptype == "constantValue":
            const_vals.append(member)
        if "probTable" in ptype:
            if "X" in ptype: prob_x.append(member)
            elif "Y" in ptype: prob_y.append(member)
            elif "Z" in ptype: prob_z.append(member)
            else: prob_a.append(member)
        if "timesTable" in ptype and "Simple" not in ptype:
            times_t.append(member)
        if "timesSimpleTable" in ptype:
            times_simple.append(member)

    members = prop.get("members", [])
    if not members:
        return result

    structure = prop.get("structure") or _bg(members[0]).get("structure", "")

    if structure == "ChildParticleProperty":
        cv = _get_value(members[0])
        bg_name = _bg(members[0]).get("name", "")
        bgt = members[0].get("binGroupType", "")
        pn = members[0].get("binPropertyName", "")
        pt = members[0].get("binPropertyType", "")
        result.append(f"{_sp(sp)}{bg_name}: {bgt} {{\r\n")
        result.append(f"{_sp(sp+1)}childrenIdentifiers: list[embed] = {{\r\n")
        result.append(f"{_sp(sp+2)}VfxChildIdentifier {{\r\n")
        result.append(f"{_sp(sp+3)}{pn}: {pt} = {cv}\r\n")
        result.append(f"{_sp(sp+2)}}}\r\n")
        result.append(f"{_sp(sp+1)}}}\r\n")
        result.append(f"{_sp(sp)}}}\r\n")

    elif structure == "ColorTypeProperty":
        cv = members[0].get("value")
        if isinstance(cv, list) and len(cv) >= 2:
            dv = members[0].get("defaultValue")
            if cv[1] != dv:
                pn = members[0].get("binPropertyName", "") or prop.get("name", "")
                bgt = members[0].get("binGroupType", "")
                axis = cv[0] if isinstance(cv[0], str) else ""
                result.append(f"{_sp(sp)}{pn}{axis}: {bgt} = {_fmt_num(cv[1])}\r\n")

    elif structure == "MultConstantValueProperty":
        bgt = members[0].get("binGroupType", "")
        result.append(f"{_sp(sp)}{prop['name']}: {bgt} {{\r\n")
        _, cv_lines = _write_constant_value(prop, sp + 1)
        result.extend(cv_lines)
        result.append(f"{_sp(sp)}}}\r\n")

    elif structure == "ParentObjectProperty":
        property_type = prop.get("propertyType", "")
        if property_type:
            result.append(f"{_sp(sp)}{property_type} {{\r\n")
            for member in members:
                result.extend(_write_property(member, sp + 1))
            result.append(f"{_sp(sp)}}}\r\n")

    elif structure == "SimpleProperty":
        cv = _get_value(members[0])
        dv = members[0].get("defaultValue")
        if str(cv) != str(dv):
            pn = members[0].get("binPropertyName", "") or prop.get("name", "")
            bgt = members[0].get("binGroupType", "")
            result.append(f"{_sp(sp)}{pn}: {bgt} = {cv}\r\n")

    elif structure == "SimpleObjectProperty":
        dv = members[0].get("defaultValue")
        cv = members[0].get("value")
        if str(cv) != str(dv):
            bgt = members[0].get("binGroupType", "")
            is_str_array = members[0].get("troybinType") == "STRINGS_NO_PATH"

            if is_str_array and isinstance(cv, list):
                result.append(f"{_sp(sp)}{prop['name']}: {bgt} = {{\r\n")
                for item in cv:
                    result.append(f'{_sp(sp+1)}"{item}"\r\n')
                result.append(f"{_sp(sp)}}}\r\n")
            elif _bg(members[0]).get("name") == "emitRotationAxes":
                result.append(f"{_sp(sp)}{prop['name']}: {bgt} = {{\r\n")
                for m in members:
                    v = m.get("value", [])
                    if isinstance(v, list) and len(v) >= 3:
                        result.append(f"{_sp(sp+1)}{{ {_fmt_num(v[0])}, {_fmt_num(v[1])}, {_fmt_num(v[2])} }}\r\n")
                result.append(f"{_sp(sp)}}}\r\n")
            else:
                result.append(f"{_sp(sp)}{prop['name']}: {bgt} = {{\r\n")
                _, cv_lines = _write_constant_value(prop, sp + 1, True, True)
                result.extend(cv_lines)
                result.append(f"{_sp(sp)}}}\r\n")

    elif structure == "SimpleObjectVariableProperty":
        cv_const, cv_lines = _write_constant_value(const_vals, sp + 1, False)

        has_dynamics = prob_x or prob_y or prob_z or prob_a or times_t or times_simple or force_dynamics

        if cv_lines or has_dynamics:
            # Use constantValue entry's type for outer wrapper, not dynamics entry
            bgt = members[0].get("binGroupType", "")
            if const_vals:
                bgt = const_vals[0].get("binGroupType", bgt)
            # Never use "pointer = VfxAnimated..." as outer type
            if bgt.startswith("pointer ="):
                pt = _bg(members[0]).get("propertyType", "ValueVector3")
                bgt = f"embed = {pt}" if pt else "embed = ValueVector3"
            result.append(f"{_sp(sp)}{prop['name']}: {bgt} {{\r\n")
            result.extend(cv_lines)

            if has_dynamics:
                result.extend(_write_dynamics(cv_const, prop, prob_x, prob_y, prob_z, prob_a,
                                              sp + 1, times_t, times_simple))
            result.append(f"{_sp(sp)}}}\r\n")

    elif structure == "ShapeRotationAnglesProperty":
        bgt = members[0].get("binGroupType", "")
        result.append(f"{_sp(sp)}{prop['name']}: {bgt} {{\r\n")

        # Separate X and Y times tables
        times_x, times_y = [], []
        for t in times_t:
            tn = t.get("troybinName", "")
            if "e-rotation1" in tn:
                times_x.append(t)
            elif "e-rotation2" in tn:
                times_y.append(t)

        # Write X rotation
        const_x = next((c for c in const_vals if "e-rotation1" in c.get("troybinName", "")), None)
        prob_x_rot = [p for p in prob_x if "e-rotation1" in p.get("troybinName", "")]
        if prob_x_rot or times_x or const_x:
            result.append(f"{_sp(sp+1)}ValueFloat {{\r\n")
            if const_x:
                result.append(f"{_sp(sp+2)}constantValue: f32 = {_get_value(const_x)}\r\n")
            if prob_x_rot or times_x:
                result.extend(_write_dynamics(
                    _get_value(const_x) if const_x else "0",
                    {"members": [const_x] if const_x else members},
                    prob_x_rot, [], [], [], sp + 2, times_x, []))
            result.append(f"{_sp(sp+1)}}}\r\n")

        # Write Y rotation
        const_y = next((c for c in const_vals if "e-rotation2" in c.get("troybinName", "")), None)
        prob_y_rot = [p for p in prob_y if "e-rotation2" in p.get("troybinName", "")]
        if prob_y_rot or times_y or const_y:
            result.append(f"{_sp(sp+1)}ValueFloat {{\r\n")
            if const_y:
                result.append(f"{_sp(sp+2)}constantValue: f32 = {_get_value(const_y)}\r\n")
            if prob_y_rot or times_y:
                result.extend(_write_dynamics(
                    _get_value(const_y) if const_y else "0",
                    {"members": [const_y] if const_y else members},
                    prob_y_rot, [], [], [], sp + 2, times_y, []))
            result.append(f"{_sp(sp+1)}}}\r\n")

        result.append(f"{_sp(sp)}}}\r\n")

    return result


# ── Main WriteBin ────────────────────────────────────────────────────────────

def _is_value(value, expected):
    try:
        return abs(float(value) - float(expected)) <= 1e-6
    except (TypeError, ValueError):
        return value == expected


def _write_spawn_shape(prop, spacing):
    """Write the current Troygrade SpawnShape variants."""
    members = prop.get("members", [])
    if (
        len(members) == 1
        and members[0].get("name") == "emitOffset"
        and len(members[0].get("members", [])) == 1
        and members[0]["members"][0].get("troybinName") == "p-offset"
    ):
        value = _get_value(members[0]["members"][0])
        return [
            f"{_sp(spacing)}SpawnShape: pointer = VfxShapePointDoNotUse {{\r\n",
            f"{_sp(spacing + 1)}emitOffset: vec3 = {value}\r\n",
            f"{_sp(spacing)}}}\r\n",
        ]

    emit_offset = next((m for m in members if m.get("name") == "emitOffset"), None)
    if emit_offset is None:
        return []

    offset_members = emit_offset.get("members", [])
    flags1 = bool(offset_members) and len(offset_members) > 1 and all(
        member.get("troybinName") == "p-offset"
        or (
            member.get("troybinType") == "TWO_DOUBLE"
            and isinstance(member.get("value"), (list, tuple))
            and len(member["value"]) >= 2
            and (
                (_is_value(member["value"][0], 0) and _is_value(member["value"][1], 0))
                or (_is_value(member["value"][0], 0) and _is_value(member["value"][1], -1))
                or (_is_value(member["value"][0], 1) and _is_value(member["value"][1], 1))
            )
        )
        for member in offset_members
    )
    if flags1:
        offset_value = next(
            (m for m in offset_members if m.get("troybinName") == "p-offset"),
            None,
        )
        value = offset_value.get("value", []) if offset_value else []
        rotations = next(
            (m for m in members if m.get("name") == "emitRotationAngles"),
            None,
        )
        is_cylinder = False
        if rotations:
            rotation1_p1 = next(
                (m for m in rotations.get("members", []) if m.get("troybinName") == "e-rotation1P1"),
                None,
            )
            rotation1_p2 = next(
                (m for m in rotations.get("members", []) if m.get("troybinName") == "e-rotation1P2"),
                None,
            )
            v1 = rotation1_p1.get("value", []) if rotation1_p1 else []
            v2 = rotation1_p2.get("value", []) if rotation1_p2 else []
            is_cylinder = (
                len(v1) >= 2 and len(v2) >= 2
                and _is_value(v1[0], 0) and _is_value(v1[1], 0)
                and _is_value(v2[0], 1) and _is_value(v2[1], 360)
            )

        if is_cylinder:
            lines = [
                f"{_sp(spacing)}SpawnShape: pointer = VfxShapeCylinder {{\r\n",
                f"{_sp(spacing + 1)}flags: u8 = 1\r\n",
            ]
            if len(value) >= 1:
                lines.append(f"{_sp(spacing + 1)}radius: f32 = {_fmt_num(value[0])}\r\n")
            if len(value) >= 2 and not _is_value(value[1], 0):
                lines.append(f"{_sp(spacing + 1)}height: f32 = {_fmt_num(value[1])}\r\n")
            lines.append(f"{_sp(spacing)}}}\r\n")
            return lines

        lines = [
            f"{_sp(spacing)}SpawnShape: pointer = VfxShapeBox {{\r\n",
            f"{_sp(spacing + 1)}flags: u8 = 1\r\n",
        ]
        if offset_value is not None:
            lines.append(f"{_sp(spacing + 1)}Size: vec3 = {_get_value(offset_value)}\r\n")
        lines.append(f"{_sp(spacing)}}}\r\n")
        return lines

    legacy_lines = []
    for member in members:
        legacy_lines.extend(_write_property(member, spacing + 1))
    if not legacy_lines:
        return []
    return [
        f"{_sp(spacing)}SpawnShape: pointer = VfxShapeLegacy {{\r\n",
        *legacy_lines,
        f"{_sp(spacing)}}}\r\n",
    ]


def write_bin(bin_data, default_file_path):

    def write_emitters(emitter_list, type_string, spacing):
        result = []
        result.append(f"{_sp(spacing+1)}{type_string}: list[pointer] = {{\r\n")

        for emitter in emitter_list:
            props_written = []

            for prop in emitter:
                name = prop.get("name", "")

                if name == "SpawnShape":
                    props_written.extend(_write_spawn_shape(prop, spacing + 3))

                elif name == "shape":
                    lines = []
                    for member in prop.get("members", []):
                        lines.extend(_write_property(member, spacing + 4))
                    if lines:
                        props_written.append(f"{_sp(spacing+3)}shape: embed = VfxShape {{\r\n")
                        props_written.extend(lines)
                        props_written.append(f"{_sp(spacing+3)}}}\r\n")

                elif name == "primitive":
                    # Skip standalone primitive entry — handled by the primitive* block below
                    pass

                elif "primitive" in name and name not in ("primitiveNone",):
                    vfx_map = {
                        "primitiveArbitraryQuad": (None, None, None),
                        "primitiveArbitraryTrail": ("VfxPrimitiveArbitraryTrail", "mTrail", "VfxTrailDefinitionData"),
                        "primitiveMesh": ("VfxPrimitiveMesh", "mMesh", "VfxMeshDefinitionData"),
                        "primitiveAttachedMesh": ("VfxPrimitiveAttachedMesh", "mMesh", "VfxMeshDefinitionData"),
                        "primitiveAttachedMeshEmpty": ("VfxPrimitiveAttachedMesh", "mMesh", "VfxMeshDefinitionData"),
                        "primitiveTrail": ("VfxPrimitiveCameraTrail", "mTrail", "VfxTrailDefinitionData"),
                        "primitiveBeam": ("VfxPrimitiveBeam", None, None),
                        "primitivePlanarProjection": ("VfxPrimitivePlanarProjection", "mProjection", "VfxProjectionDefinitionData"),
                        "primitiveRay": (None, None, None),
                    }

                    if name == "primitiveArbitraryQuad":
                        props_written.append(f"{_sp(spacing+3)}primitive: pointer = VfxPrimitiveArbitraryQuad {{}}\r\n")
                    elif name == "primitiveRay":
                        props_written.append(f"{_sp(spacing+3)}primitive: pointer = VfxPrimitiveRay {{}}\r\n")
                    elif name == "primitiveAttachedMeshEmpty" and not prop.get("members"):
                        props_written.append(
                            f"{_sp(spacing+3)}primitive: pointer = VfxPrimitiveAttachedMesh {{}}\r\n"
                        )
                    elif name in vfx_map:
                        vfx_cls, sub_key, sub_cls = vfx_map[name]
                        if vfx_cls:
                            props_written.append(f"{_sp(spacing+3)}primitive: pointer = {vfx_cls} {{\r\n")

                            if name == "primitiveBeam":
                                mesh_e = [m for m in prop.get("members", []) if m.get("name") == "mMesh"]
                                beam_e = [m for m in prop.get("members", []) if m.get("name") != "mMesh"]
                                if mesh_e:
                                    props_written.append(f"{_sp(spacing+4)}mMesh: embed = VfxMeshDefinitionData {{\r\n")
                                    for m in mesh_e:
                                        props_written.extend(_write_property(m, spacing + 5))
                                    props_written.append(f"{_sp(spacing+4)}}}\r\n")
                                if beam_e:
                                    props_written.append(f"{_sp(spacing+4)}mBeam: embed = VfxBeamDefinitionData {{\r\n")
                                    for m in beam_e:
                                        props_written.extend(_write_property(m, spacing + 5))
                                    props_written.append(f"{_sp(spacing+4)}}}\r\n")
                                props_written.append(f"{_sp(spacing+3)}}}\r\n")
                            elif sub_key:
                                props_written.append(f"{_sp(spacing+4)}{sub_key}: embed = {sub_cls} {{\r\n")
                                for member in prop.get("members", []):
                                    props_written.extend(_write_property(member, spacing + 5))
                                props_written.append(f"{_sp(spacing+4)}}}\r\n")
                                props_written.append(f"{_sp(spacing+3)}}}\r\n")

                elif name == "distortionDefinition":
                    props_written.append(f"{_sp(spacing+3)}distortionDefinition: pointer = VfxDistortionDefinitionData {{\r\n")
                    for member in prop.get("members", []):
                        props_written.extend(_write_property(member, spacing + 4))
                    props_written.append(f"{_sp(spacing+3)}}}\r\n")

                elif name == "fieldCollectionDefinition":
                    field_type_map = {
                        "fieldAccelerationDefinitions": "Acceleration",
                        "fieldAttractionDefinitions": "Attraction",
                        "fieldDragDefinitions": "Drag",
                        "fieldNoiseDefinitions": "Noise",
                        "fieldOrbitalDefinitions": "Orbital",
                    }
                    lines = []
                    for member in prop.get("members", []):
                        ft = field_type_map.get(member.get("name"), "")
                        if ft:
                            lines.append(f"{_sp(spacing+4)}field{ft}Definitions: list[embed] = {{\r\n")
                            for def_group in member.get("members", []):
                                lines.append(f"{_sp(spacing+5)}VfxField{ft}DefinitionData {{\r\n")
                                if isinstance(def_group, list):
                                    for memb in def_group:
                                        lines.extend(_write_property(memb, spacing + 6))
                                elif isinstance(def_group, dict):
                                    lines.extend(_write_property(def_group, spacing + 6))
                                lines.append(f"{_sp(spacing+5)}}}\r\n")
                            lines.append(f"{_sp(spacing+4)}}}\r\n")

                    if lines:
                        props_written.append(f"{_sp(spacing+3)}fieldCollectionDefinition: pointer = VfxFieldCollectionDefinitionData {{\r\n")
                        props_written.extend(lines)
                        props_written.append(f"{_sp(spacing+3)}}}\r\n")

                elif name == "materialOverrideDefinitions":
                    lines = []
                    for member_group in prop.get("members", []):
                        mm = member_group.get("members", []) if isinstance(member_group, dict) else member_group
                        lines.append(f"{_sp(spacing+4)}VfxMaterialOverrideDefinitionData {{\r\n")
                        for memb in (mm if isinstance(mm, list) else [mm]):
                            if isinstance(memb, list):
                                for m in memb:
                                    lines.extend(_write_property(m, spacing + 5))
                            else:
                                lines.extend(_write_property(memb, spacing + 5))
                        lines.append(f"{_sp(spacing+4)}}}\r\n")
                    if lines:
                        props_written.append(f"{_sp(spacing+3)}MaterialOverrideDefinitions: list[embed] = {{\r\n")
                        props_written.extend(lines)
                        props_written.append(f"{_sp(spacing+3)}}}\r\n")

                elif name == "textureMult":
                    props_written.append(f"{_sp(spacing+3)}textureMult: pointer = VfxTextureMultDefinitionData {{\r\n")
                    for member in prop.get("members", []):
                        props_written.extend(_write_property(member, spacing + 4))
                    props_written.append(f"{_sp(spacing+3)}}}\r\n")

                elif name == "0xbc022424":
                    props_written.append(f"{_sp(spacing+3)}LegacySimple: pointer = VfxEmitterLegacySimple {{\r\n")
                    for member in prop.get("members", []):
                        props_written.extend(_write_property(member, spacing + 4))
                    props_written.append(f"{_sp(spacing+3)}}}\r\n")

                else:
                    props_written.extend(_write_property(prop, spacing + 3))

            if props_written:
                result.append(f"{_sp(spacing+2)}VfxEmitterDefinitionData {{\r\n")
                result.extend(props_written)
                result.append(f"{_sp(spacing+2)}}}\r\n")

        result.append(f"{_sp(spacing+1)}}}\r\n")
        return result

    # ── Main output ──────────────────────────────────────────────────────
    spacing = 1
    final = [
        "#PROP_text\r\n",
        'type: string = "PROP"\r\n',
        "version: u32 = 3\r\n",
        "linked: list[string] = {}\r\n",
        "entries: map[hash,embed] = {\r\n",
        f'{_sp(spacing)}"{default_file_path + "/" if default_file_path else ""}{bin_data["name"]}" = VfxSystemDefinitionData {{\r\n',
    ]

    if bin_data["emitters"]["complex"]:
        final.extend(write_emitters(bin_data["emitters"]["complex"],
                                     "complexEmitterDefinitionData", spacing))

    if bin_data["emitters"]["simple"]:
        final.extend(write_emitters(bin_data["emitters"]["simple"],
                                     "simpleEmitterDefinitionData", spacing))

    for sys_prop in bin_data.get("system", []):
        final.extend(_write_property(sys_prop, spacing + 1))

    final.append(f"{_sp(spacing)}}}\r\n")
    final.append("}\r\n")

    # Unknown properties
    if bin_data.get("unknowns"):
        unknowns = []
        for u in bin_data["unknowns"]:
            if ": " in u:
                parts = u.split(": ", 1)
                # Skip commented-out properties (start with '), GroupPart entries, and UNKNOWN_HASHES
                if (len(parts) >= 2 and not parts[1].startswith("'") and
                    "GroupPart" not in parts[1] and not parts[0].startswith("UNKNOWN")):

                    unknowns.append(u)
            else:
                unknowns.append(u)
        if unknowns:
            final.append("\r\n\r\n")
            final.append("Troygrade was unable to translate the following properties: \r\n")
            for u in unknowns:
                final.append(f"{u}\r\n")

    return "".join(final)
