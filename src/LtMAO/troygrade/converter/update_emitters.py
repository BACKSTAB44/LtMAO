"""
Stage 4: UpdateEmitters — transforms emitter properties.
Direct port of UpdateEmitters from _bundle.cjs lines 12676-13377.
"""

import copy
import re


def _check_value_type(value):
    if value is None:
        return ""
    if not isinstance(value, (list, tuple)):
        return ""
    m = {1: "ONE_DOUBLE", 2: "TWO_DOUBLE", 3: "THREE_DOUBLE", 4: "FOUR_DOUBLE", 5: "FIVE_DOUBLE"}
    return m.get(len(value), "ONE_DOUBLE")


def _get_multi_name(name_prop):
    if name_prop and name_prop[-1].isdigit():
        return name_prop[:-1], int(name_prop[-1]) + 1
    return name_prop, 1


def _get_new_properties(properties, emitter_name):
    new_props = copy.deepcopy(properties)
    for p in new_props:
        bg = p.get("binGroup")
        if isinstance(bg, dict) and bg.get("name") == "emitterName":
            p["value"] = emitter_name
    return new_props


def _find_prop_index(props, troybin_name):
    for i, p in enumerate(props):
        if p.get("troybinName") == troybin_name:
            return i
    return -1

def _apply_simple_emitter_upgrade(prop):
    """Apply Leischii's simple-emitter value upgrades without JS type assumptions."""
    upgrade_type = prop.get("upgradeType")
    value = prop.get("value")

    if upgrade_type == "TWO_DOUBLE_TO_ONE":
        if isinstance(value, (list, tuple)):
            parts = list(value)
        elif isinstance(value, str):
            parts = value.strip().strip('"').split()
        else:
            parts = [value]

        def number(part):
            try:
                return float(part)
            except (TypeError, ValueError):
                return None

        if any(number(part) == 1.0 for part in parts):
            prop["value"] = 1
        elif (
            (isinstance(value, str) and value.strip().strip('"') in ("0", "0.0"))
            or (isinstance(value, (int, float)) and float(value) == 0.0)
            or (len(parts) > 1 and all(number(part) == 0.0 for part in parts))
        ):
            prop["value"] = 0

    elif upgrade_type in ("FILL_ZERO", "MULTIPLY"):
        multiply = upgrade_type == "MULTIPLY"
        values = list(value) if isinstance(value, (list, tuple)) else [value]
        if len(values) == 1:
            item = values[0]
            prop["value"] = [
                item,
                item if multiply else 0,
                item if multiply else 0,
            ]
        elif len(values) == 2:
            first, second = values
            prop["value"] = [
                first,
                second,
                second if multiply else 0,
                second if multiply else 0,
            ]




def _bg_name(prop):
    bg = prop.get("binGroup")
    if isinstance(bg, dict):
        return bg.get("name", "")
    return ""


def _sv_name(prop, idx):
    """Get simpleValue[idx], handling both dict and string entries."""
    sv = prop.get("simpleValue")
    if not sv or not isinstance(sv, list) or idx >= len(sv):
        return None
    return sv[idx]


def _sv_group_name(prop):
    """Get the name from simpleValue[3] (the binGroup object)."""
    sv3 = _sv_name(prop, 3)
    if isinstance(sv3, dict):
        return sv3.get("name", "")
    return str(sv3) if sv3 else ""


def _simple_scalar_value(value):
    """Collapse a legacy simple-emitter vector to its scalar component.

    The legacy schema stores properties such as birthScale as ValueFloat,
    even when the source complex emitter uses ValueVector3. Match the scalar
    selection used for the constant property when scaling its timesTable.
    """
    if isinstance(value, (list, tuple)):
        if not value:
            return 0
        if value[0] == 0:
            if len(value) > 1 and value[1] != 0:
                return value[1]
            if len(value) > 2 and value[2] != 0:
                return value[2]
        return value[0]
    return value


def _multiply_animation_times_value(value, multiplier):
    """Multiply the value components of a timesTable entry by its base value."""
    if not isinstance(value, (list, tuple)) or len(value) < 2:
        return value

    factors = list(multiplier) if isinstance(multiplier, (list, tuple)) else [multiplier]
    if not factors:
        return value

    components = list(value[1:])
    # A scalar animation curve applied to a vector base value drives every axis.
    if len(components) == 1 and len(factors) > 1:
        components *= len(factors)

    result = [value[0]]
    for index, component in enumerate(components):
        factor = (
            factors[index]
            if index < len(factors)
            else factors[0] if len(factors) == 1
            else 1
        )
        if isinstance(component, (int, float)) and isinstance(factor, (int, float)):
            result.append(component * factor)
        else:
            result.append(component)
    return result


def update_emitters(data):
    if not data:
        return []

    troybin_data = copy.deepcopy(data)
    emitters = []
    emitters_to_remove = []

    for emit in troybin_data:
        source_properties = emit.get("properties", [])
        # Do not materialize blank TROYBIN section placeholders as synthetic
        # emitters with only the default particleLinger value.
        if not source_properties:
            continue

        # An explicitly disabled emitter is omitted by the upstream
        # Troygrade migration pipeline.
        if any(
            _bg_name(prop) == "disabled" and bool(prop.get("value"))
            for prop in source_properties
        ):
            continue

        emitter = copy.deepcopy(emit)
        properties_to_add = []
        properties_to_remove = []
        updated_emitter = {
            "name": emitter["name"],
            "properties": [],
            "order": emitter.get("order", 0),
            "isSimple": emitter.get("isSimple", False),
        }

        has_linger = False
        upgrade_simple_emitter = (
            bool(emitter.get("isSimple"))
            and not any(
                item.get("simpleEmitter") and not item.get("upgradeType")
                for item in emitter.get("properties", [])
            )
        )

        for prop in emitter.get("properties", []):
            p = copy.deepcopy(prop)
            bg_name = _bg_name(p)

            # e-life = -1: remove e-life and optionally p-life
            if bg_name == "lifetime" and p.get("value") == -1:
                has_table = _find_prop_index(emitter["properties"], "p-lifeP") != -1 or \
                            any("p-lifeP" in pr.get("troybinName", "") for pr in emitter["properties"])
                properties_to_remove.append("e-life")
                if not has_table:
                    properties_to_remove.append("p-life")

            # Multiply timesTable values with constValue for e-rate and p-life
            if p.get("troybinName") in ("e-rate", "p-life"):
                for j in range(1, 10):
                    tt_name = f"{p['troybinName']}{j}"
                    tt_idx = _find_prop_index(emitter["properties"], tt_name)
                    if tt_idx != -1:
                        properties_to_remove.append(tt_name)
                        tt_entry = copy.deepcopy(emitter["properties"][tt_idx])
                        tt_entry["value"] = [
                            tt_entry["value"][0],
                            tt_entry["value"][1] * p["value"]
                        ]
                        properties_to_add.append(tt_entry)

            # Handle rotation entries
            if p.get("troybinName") in ("e-rotation1", "e-rotation2", "e-rotation3"):
                axis_name = f"{p['troybinName']}-axis"
                axis_idx = _find_prop_index(emitter["properties"], axis_name)

                if axis_idx != -1:
                    properties_to_remove.append(axis_name)
                    axis_entry = copy.deepcopy(emitter["properties"][axis_idx])
                    # Replace 1 with 1.00000012
                    new_val = [1.00000012 if v == 1 else v for v in axis_entry["value"]]
                    axis_entry["value"] = new_val
                else:
                    axis_entry = {
                        "troybinName": axis_name,
                        "troybinType": "THREE_DOUBLE",
                        "binGroup": {
                            "name": "emitRotationAxes",
                            "members": ["e-rotation1-axis", "e-rotation2-axis", "e-rotation3-axis"],
                            "structure": "SimpleObjectProperty",
                            "order": 50.4,
                            "parent": {
                                "name": "shape",
                                "members": ["birthTranslation", "emitOffset", "emitRotationAngles", "emitRotationAxes"],
                                "structure": "",
                                "order": 50,
                            }
                        },
                        "binGroupType": "list[vec3]",
                        "binPropertyName": "",
                        "binPropertyType": "",
                        "value": [0, 1.00000012, 0],
                    }

                properties_to_add.append(axis_entry)

            # Track linger
            if bg_name == "particleLinger":
                has_linger = True

            # Color table multiplication
            if p.get("troybinName") in ("p-xrgba", "e-rgba", "p-bindtoemitter"):
                color_not_default = False
                val = p.get("value")
                if isinstance(val, list) and len(val) >= 4:
                    for i in range(4):
                        if val[i] != 1:
                            color_not_default = True

                if color_not_default:
                    for j in range(1, 21):
                        pname = f"{p['troybinName']}{j}"
                        tt_idx = _find_prop_index(emitter["properties"], pname)
                        if tt_idx != -1:
                            properties_to_remove.append(pname)
                            tt_entry = copy.deepcopy(emitter["properties"][tt_idx])
                            new_val = [tt_entry["value"][0]]
                            for k in range(1, 5):
                                if k < len(tt_entry["value"]):
                                    new_val.append(tt_entry["value"][k] * val[k - 1])
                            tt_entry["value"] = new_val
                            properties_to_add.append(tt_entry)

            # Read empty primitive correctly
            if bg_name == "primitive":
                if p.get("value") in ("primitiveArbitraryQuad", "primitiveRay"):
                    prim_entry = copy.deepcopy(p)
                    prim_entry["binGroup"]["name"] = p["value"]
                    properties_to_add.append(prim_entry)

            # Material overrides
            if bg_name == "baseTexture":
                original_emitter = copy.deepcopy(emit)
                parent = p.get("binGroup", {}).get("parent")
                if isinstance(parent, list) and parent:
                    parent_name = parent[0].get("name", "")
                else:
                    parent_name = parent.get("name", "") if isinstance(parent, dict) else ""

                material_props = [
                    mp for mp in original_emitter.get("properties", [])
                    if (isinstance(mp.get("binGroup", {}).get("parent"), list) and
                        mp["binGroup"]["parent"] and
                        mp["binGroup"]["parent"][0].get("name") == parent_name and
                        (not mp.get("definitionId") or mp["definitionId"] == p.get("definitionId")))
                ]

                for mp in material_props:
                    properties_to_remove.append(mp["troybinName"])
                    if isinstance(mp.get("binGroup", {}).get("parent"), list):
                        mp["binGroup"]["parent"] = mp["binGroup"]["parent"][0]
                    if isinstance(mp.get("binGroup", {}).get("parent"), dict):
                        mp["binGroup"]["parent"]["definitionName"] = p.get("definitionId")
                    properties_to_add.append(mp)

            # Field definitions — inline field emitter properties
            if bg_name and "field" in bg_name.lower() and bg_name.startswith("field"):
                field_val = p.get("value", "")
                field_emitter_idx = -1
                for fi, fe in enumerate(troybin_data):
                    if f'"{fe["name"]}"' == str(field_val) or f'"{fe["name"]}"' == f"'{field_val}":
                        field_emitter_idx = fi
                        break

                if field_emitter_idx != -1:
                    field_emitter = troybin_data[field_emitter_idx]

                    if not p.get("definitionId"):
                        for fp in field_emitter.get("properties", []):
                            field_prop = copy.deepcopy(fp)

                            if (field_prop.get("troybinName") == "f-accel" and
                                isinstance(field_prop.get("value"), (int, float))):
                                field_prop["binGroup"]["propertyType"] = "ValueFloat"
                                field_prop["binPropertyType"] = "f32"

                            fp_parent = field_prop.get("binGroup", {}).get("parent")
                            if isinstance(fp_parent, list):
                                correct = next((pp for pp in fp_parent if pp.get("name") == bg_name), None)
                                if correct:
                                    field_prop["binGroup"]["parent"] = correct

                            if isinstance(field_prop.get("binGroup", {}).get("parent"), dict):
                                field_prop["binGroup"]["parent"]["definitionName"] = field_emitter["name"]
                            properties_to_add.append(field_prop)

                    if field_emitter["name"] not in emitters_to_remove:
                        emitters_to_remove.append(field_emitter["name"])

                properties_to_remove.append(p.get("troybinName", ""))

            # ── Simple emitter handling ──────────────────────────────────
            if emitter.get("isSimple"):
                is_simple_property = bool(p.get("simpleValue"))
                normal_property = None

                if is_simple_property and upgrade_simple_emitter:
                    property_to_add_index = _find_prop_index(
                        properties_to_add, p.get("troybinName", "")
                    )
                    new_property = copy.deepcopy(
                        properties_to_add[property_to_add_index]
                        if property_to_add_index != -1 else p
                    )

                    # Match Leischii's upgrade branch, but safely handle numeric
                    # values such as 0/1 instead of calling .split() on a number.
                    if new_property.get("upgradeType") != "UNCHANGED":
                        _apply_simple_emitter_upgrade(new_property)

                        # MULTIPLY animation entries by the upgraded base vector.
                        # For example, p-scale=15 and p-scale1=0 1 must become
                        # a Vec3 sample of {15, 15, 15}, not {1, 1, 1}.
                        if (
                            new_property.get("upgradeType") == "MULTIPLY"
                            and "timesTable" in str(new_property.get("binPropertyName", ""))
                        ):
                            base_name = re.sub(
                                r"\d+$", "", new_property.get("troybinName", "")
                            )
                            base_index = _find_prop_index(properties_to_add, base_name)
                            if base_index != -1:
                                new_property["value"] = _multiply_animation_times_value(
                                    new_property.get("value"),
                                    properties_to_add[base_index].get("value", 1),
                                )

                        property_name = new_property.get("troybinName", "")
                        if property_name not in properties_to_remove:
                            properties_to_remove.append(property_name)

                        if property_to_add_index != -1:
                            properties_to_add[property_to_add_index] = new_property
                        else:
                            properties_to_add.append(new_property)
                    continue
                simple_property = None

                if is_simple_property:
                    is_lifetime = bg_name == "particleLifetime"
                    has_both = (is_lifetime and
                        _find_prop_index(emitter["properties"], "p-lifeP1") != -1 and
                        _find_prop_index(emitter["properties"], "p-life1") != -1)

                    if not is_lifetime or has_both:
                        pn = p.get("binPropertyName", "")
                        if pn == "constantValue" or bg_name == "scaleBias":
                            val = p.get("value")
                            value_type = _check_value_type(val)
                            n_bin_type = p.get("binPropertyType", "")
                            s_bin_type = _sv_name(p, 2) or ""

                            if value_type == p.get("troybinType"):
                                if bg_name == "scaleBias":
                                    n_value = val
                                    s_value = val
                                else:
                                    n_value = val
                                    s_value = _simple_scalar_value(val)
                            elif bg_name in ("birthRotationalVelocity0", "birthRotation0"):
                                n_value = [val, 0, 0] if not isinstance(val, list) else val
                                s_value = val if not isinstance(val, list) else val[0]
                            elif bg_name == "bindWeight":
                                n_value = val
                                s_value = [val, val] if not isinstance(val, list) else val
                            else:
                                if isinstance(val, list):
                                    n_value = val
                                    s_value = val[0]
                                else:
                                    n_value = [val, val, val]
                                    s_value = val
                                n_bin_type = "vec3"

                            normal_property = copy.deepcopy(p)
                            normal_property["value"] = n_value
                            normal_property["binPropertyType"] = n_bin_type

                            simple_property = {
                                "troybinName": p["troybinName"],
                                "troybinType": _sv_name(p, 0) or "",
                                "binGroup": copy.deepcopy(_sv_name(p, 3) or {}),
                                "binGroupType": _sv_name(p, 1) or "",
                                "binPropertyName": "" if bg_name == "bindWeight" else p.get("binPropertyName", ""),
                                "binPropertyType": s_bin_type,
                                "value": s_value,
                            }
                        else:
                            # Non-constantValue property (probTable/timesTable entries)
                            complex_value = p.get("value")
                            simple_value = p.get("value")
                            sv4 = _sv_name(p, 4) or ""

                            if isinstance(sv4, str) and "timesTable" in sv4 and bg_name != "particleLifetime":
                                if isinstance(complex_value, list) and len(complex_value) >= 2:
                                    complex_value = [
                                        complex_value[0],
                                        complex_value[1],
                                        complex_value[1],
                                        complex_value[1],
                                    ]

                            normal_property = {
                                "troybinName": p["troybinName"],
                                "troybinType": _sv_name(p, 0) or "",
                                "binGroup": copy.deepcopy(p.get("binGroup")),
                                "binGroupType": p.get("binGroupType", ""),
                                "binPropertyName": sv4,
                                "binPropertyType": p.get("binPropertyType", "") if (isinstance(sv4, str) and "timesTable" in sv4) else (_sv_name(p, 2) or ""),
                                "value": complex_value,
                            }

                            sv3_name = _sv_group_name(p)
                            if bg_name != sv3_name:
                                if isinstance(sv4, str) and "timesTable" in sv4 and bg_name != "particleLifetime":
                                    const_name = p["troybinName"][:-1]
                                    if const_name and const_name[-1] == "P":
                                        const_name = const_name[:-1]
                                    const_idx = _find_prop_index(emitter["properties"], const_name)
                                    if const_idx != -1:
                                        const_prop = emitter["properties"][const_idx]
                                        cv = _simple_scalar_value(const_prop.get("value", 1))
                                        if isinstance(simple_value, list) and len(simple_value) >= 2:
                                            simple_value = [simple_value[0], simple_value[1] * cv]

                                simple_property = {
                                    "troybinName": p["troybinName"],
                                    "troybinType": _sv_name(p, 0) or "",
                                    "binGroup": copy.deepcopy(_sv_name(p, 3) or {}),
                                    "binGroupType": _sv_name(p, 1) or "",
                                    "binPropertyName": sv4,
                                    "binPropertyType": _sv_name(p, 2) or "",
                                    "value": simple_value,
                                }
                            else:
                                simple_property = None

                        if simple_property is not None:
                            skip_normal = ["birthScale", "scale", "birthRotation",
                                           "birthRotationalVelocity", "particleBind",
                                           "scaleBias", "orientation"]
                            sp_bg = simple_property.get("binGroup", {})
                            sp_name = sp_bg.get("name", "") if isinstance(sp_bg, dict) else ""
                            if sp_name not in skip_normal:
                                properties_to_add.append(normal_property)
                            properties_to_add.append(simple_property)
                        else:
                            properties_to_add.append(normal_property)

                        properties_to_remove.append(p.get("troybinName", ""))

            # ── Complex emitter table multiplication ─────────────────────
            elif not emitter.get("isSimple"):
                check_props = ["p-quadrot", "p-rotvel", "p-scale", "p-worldaccel",
                               "p-xquadrot", "p-xscale", "Particle-Velocity", "Particle-Drag"]
                if p.get("troybinName") in check_props:
                    val = p.get("value")
                    # Normalize scalar to vec3
                    const_vec = val if isinstance(val, list) else [val, val, val]
                    not_default = any(const_vec[i] != 1 for i in range(min(3, len(const_vec))))

                    if not_default:
                        for j in range(1, 10):
                            pname = f"{p['troybinName']}{j}"
                            tt_idx = _find_prop_index(emitter["properties"], pname)
                            if tt_idx != -1:
                                properties_to_remove.append(pname)
                                tt_entry = copy.deepcopy(emitter["properties"][tt_idx])
                                if p.get("upgradeType") == "MULTIPLY":
                                    tt_entry["value"] = _multiply_animation_times_value(
                                        tt_entry.get("value"),
                                        const_vec,
                                    )
                                else:
                                    new_val = [tt_entry["value"][0]]
                                    for k in range(1, 4):
                                        tt_val = tt_entry["value"][k] if k < len(tt_entry["value"]) else 0
                                        new_val.append(tt_val * const_vec[k - 1])
                                    tt_entry["value"] = new_val
                                properties_to_add.append(tt_entry)

        # ── Default linger ───────────────────────────────────────────────
        if not has_linger and not emitter.get("isSimple"):
            p_idx = _find_prop_index(emitter["properties"], "p-life")
            p_lifetime = emitter["properties"][p_idx]["value"] if p_idx != -1 else 0
            if isinstance(p_lifetime, list):
                p_lifetime = p_lifetime[0] if p_lifetime else 0

            properties_to_add.append({
                "troybinName": "p-linger", "troybinType": "ONE_DOUBLE",
                "binGroup": {"name": "particleLinger", "members": [], "structure": "SimpleObjectProperty", "order": 15},
                "binGroupType": "option[f32]", "binPropertyName": "constantValue", "binPropertyType": "",
                "value": 10 + p_lifetime,
            })

        if emitter.get("isSimple"):
            if not has_linger:
                properties_to_add.append({
                    "troybinName": "p-linger", "troybinType": "ONE_DOUBLE",
                    "binGroup": {"name": "particleLinger", "members": [], "structure": "SimpleObjectProperty", "order": 15},
                    "binGroupType": "option[f32]", "binPropertyName": "constantValue", "binPropertyType": "",
                    "value": 10,
                })
            properties_to_add.append({
                "troybinName": "p-disable-mesh-z", "troybinType": "ONE_DOUBLE",
                "binGroup": {"name": "meshRenderFlags", "members": [], "structure": "SimpleProperty", "order": 57},
                "binGroupType": "u8", "binPropertyName": "", "binPropertyType": "",
                "value": 0,
            })

        if upgrade_simple_emitter:
            updated_emitter["isSimple"] = False

        # ── Apply removals and additions ─────────────────────────────────
        for p in emitter.get("properties", []):
            if p.get("troybinName") not in properties_to_remove:
                updated_emitter["properties"].append(p)
        for p in properties_to_add:
            updated_emitter["properties"].append(p)

        emitters.append(copy.deepcopy(updated_emitter))

        # Multi-use emitters
        if emitter.get("isMultiUseEntry"):
            ename, num = _get_multi_name(emitter["name"])
            for i, order_val in enumerate(emitter["isMultiUseEntry"]):
                new_name = f'"{ename}{num + i}"'
                new_props = _get_new_properties(updated_emitter["properties"], new_name)
                emitters.append({"name": new_name, "properties": new_props, "order": order_val})

    # Filter out field emitters and sort by order
    result = [e for e in emitters if e["name"] not in emitters_to_remove]
    result.sort(key=lambda e: e.get("order", 0))
    return result
