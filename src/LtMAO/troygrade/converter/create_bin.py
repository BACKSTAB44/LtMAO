"""
Stage 5a: CreateBin — groups emitter properties into bin structure.
Direct port of CreateBin from _bundle.cjs lines 13381-13725.
"""

import copy


def _bg(prop):
    """Get binGroup dict safely."""
    bg = prop.get("binGroup")
    return bg if isinstance(bg, dict) else {}


def _bg_name(prop):
    return _bg(prop).get("name", "")


def _bg_order(prop):
    return _bg(prop).get("order", 0)


def _bg_members(prop):
    m = _bg(prop).get("members", [])
    return m if isinstance(m, list) else []


def _bg_parent(prop):
    """Get parent — returns dict, list, or None."""
    return _bg(prop).get("parent")


def _bg_parent_dict(prop):
    """Get parent as a dict (resolves list to first element)."""
    p = _bg_parent(prop)
    if isinstance(p, dict):
        return p
    if isinstance(p, list) and p:
        return p[0]
    return {}


def _get_parent_attr(prop, attr, default=""):
    """Safely get an attribute from the parent, handling list parents."""
    p = _bg(prop).get("parent")
    if isinstance(p, dict):
        return p.get(attr, default)
    if isinstance(p, list):
        for pp in p:
            if isinstance(pp, dict):
                v = pp.get(attr)
                if v is not None:
                    return v
    return default


def create_bin(troybin, default_file_path, *, modern=False):
    bin_name = troybin["fileName"]
    bin_data = {
        "name": bin_name,
        "emitters": {"complex": [], "simple": []},
        "system": [],
        "unknowns": troybin.get("unknown", []),
    }

    for emitter in troybin.get("emitters", []):
        already_added = []
        bin_emitters = []

        for prop in emitter.get("properties", []):
            prop_group = _bg_name(prop)
            if prop_group in already_added:
                continue

            # Collect all properties for this group
            members = _bg_members(prop)
            if members:
                property_parts = [p for p in emitter["properties"] if _bg_name(p) == prop_group]
            else:
                property_parts = [prop]

            final_property = {}
            parent = _bg_parent(prop)

            if parent is not None:
                # If parent is a list (e.g. multiple primitives), resolve to correct one
                if isinstance(parent, list):
                    # Check if it's a primitive parent
                    if parent and parent[0].get("name", "").startswith("primitive"):
                        prim_props = [p for p in emitter["properties"] if p.get("troybinName") == "p-type"]
                        if prim_props:
                            correct = next((pp for pp in parent if pp.get("name") == prim_props[0].get("value")), parent[0])
                            parent = correct
                        else:
                            parent = parent[0]
                    else:
                        parent = parent[0]

                parent_parent = parent.get("parent") if isinstance(parent, dict) else None

                if (parent_parent is not None and isinstance(parent_parent, dict) and
                    (parent_parent.get("name", "").startswith("field") or
                     parent_parent.get("name") == "materialOverrideDefinitions")):
                    # Complex parent-parent grouping (field definitions, material overrides)
                    pp_property_parts = []
                    pp_members = parent_parent.get("members", [])

                    for parent_member in (pp_members if isinstance(pp_members, list) else []):
                        def _parent_matches(p, pm_name, pp_name):
                            par = _bg_parent(p)
                            if par is None:
                                return False
                            if isinstance(par, dict):
                                return (par.get("name") == pm_name and
                                        par.get("parent", {}).get("name") == pp_name)
                            if isinstance(par, list):
                                return any(
                                    pp.get("name") == pm_name and
                                    pp.get("parent", {}).get("name") == pp_name
                                    for pp in par if isinstance(pp, dict))
                            return False

                        parent_members = [
                            p for p in emitter["properties"]
                            if _parent_matches(p, parent_member, parent_parent.get("name"))
                        ]

                        if parent_members:
                            def_groups = list(set(
                                _get_parent_attr(p, "definitionName", "")
                                for p in parent_members
                            ))
                            troybin_properties = []

                            for def_group in def_groups:
                                matching = []
                                for member in parent_members:
                                    if _get_parent_attr(member, "definitionName") == def_group:
                                        already_added.append(_bg_name(member))
                                        member = copy.deepcopy(member)
                                        # Rename frequency to period for noise
                                        if parent_member == "fieldNoiseDefinitions" and _bg_name(member) == "frequency":
                                            member["binGroup"]["name"] = "period"
                                        matching.append({
                                            "name": _bg_name(member),
                                            "members": [member],
                                            "order": _bg_order(member),
                                        })

                                # Add default axisFraction for noise
                                if parent_member == "fieldNoiseDefinitions":
                                    if not any(bp["name"] == "axisFraction" for bp in matching):
                                        matching.append({
                                            "name": "axisFraction",
                                            "members": [{
                                                "troybinName": "f-axisfrac", "troybinType": "THREE_DOUBLE",
                                                "binGroup": {"name": "axisFraction", "members": [],
                                                    "structure": "SimpleProperty", "order": 24.5,
                                                    "parent": [{"name": "fieldNoiseDefinitions"}]},
                                                "binGroupType": "vec3", "binPropertyName": "", "binPropertyType": "",
                                                "value": [1, 1, 1],
                                            }],
                                            "order": 24.5,
                                        })

                                troybin_properties.append(matching)

                            pp_property_parts.append({
                                "name": _get_parent_attr(parent_members[0], "name", ""),
                                "members": troybin_properties,
                                "order": _get_parent_attr(parent_members[0], "order", 0),
                            })

                    final_property = {
                        "name": parent_parent.get("name", ""),
                        "members": pp_property_parts,
                        "order": parent_parent.get("order", 0),
                    }

                else:
                    # Simple parent grouping (parent already resolved from list above)
                    if not isinstance(parent, dict):
                        parent = {"name": "", "members": [], "order": 0}

                    p_members = parent.get("members", [])
                    if isinstance(p_members, list) and p_members:
                        parent_parts = []
                        for pm in p_members:
                            matching = [p for p in emitter["properties"] if _bg_name(p) == pm]
                            if matching:
                                for m in matching:
                                    already_added.append(_bg_name(m))
                                parent_parts.append({
                                    "name": _bg_name(matching[0]),
                                    "members": matching,
                                    "order": _bg_order(matching[0]),
                                })
                        parent_parts.sort(key=lambda x: x.get("order", 0))
                        final_property = {
                            "name": parent.get("name", ""),
                            "members": parent_parts,
                            "order": parent.get("order", 0),
                        }
                        if parent.get("structure"):
                            final_property["structure"] = parent["structure"]
                            final_property["propertyType"] = parent.get("propertyType", "")
                    else:
                        final_property = {
                            "name": parent.get("name", ""),
                            "members": property_parts,
                            "order": parent.get("order", 0),
                        }
                        if parent.get("structure"):
                            final_property["structure"] = parent["structure"]
                            final_property["propertyType"] = parent.get("propertyType", "")

                bin_emitters.append(final_property)
            else:
                final_property = {
                    "name": prop_group,
                    "members": property_parts,
                    "order": _bg_order(prop),
                }
                bin_emitters.append(final_property)
                already_added.append(prop_group)

        bin_emitters.sort(key=lambda x: x.get("order", 0))

        if emitter.get("isSimple"):
            bin_data["emitters"]["simple"].append(bin_emitters)
        else:
            bin_data["emitters"]["complex"].append(bin_emitters)

    # System properties
    flag_bits = [1, 0, 0, 0, 0, 1, 0, 0]
    sys_props = [
        {"name": "particleName", "members": [{
            "troybinName": "", "troybinType": "STRING_NO_PATH",
            "binGroup": {"name": "particleName", "members": [], "structure": "SimpleProperty", "order": 302},
            "binGroupType": "string", "binPropertyName": "", "binPropertyType": "",
            "value": f'"{bin_name}"',
        }]},
        {"name": "particlePath", "members": [{
            "troybinName": "", "troybinType": "STRING_PATH",
            "binGroup": {"name": "particlePath", "members": [], "structure": "SimpleProperty", "order": 303},
            "binGroupType": "string", "binPropertyName": "", "binPropertyType": "",
            "value": f'"{default_file_path + "/" if default_file_path else ""}{bin_name}"',
        }]},
    ]

    if modern:
        sys_props.append({
            "name": "objectPath", "members": [{
                "troybinName": "", "troybinType": "STRING_PATH",
                "binGroup": {"name": "objectPath", "members": [], "structure": "SimpleProperty", "order": 308},
                "binGroupType": "hash", "binPropertyName": "", "binPropertyType": "",
                "value": f'"{default_file_path + "/" if default_file_path else ""}{bin_name}"',
            }]
        })

    for sp in troybin.get("system", []):
        bg = sp.get("binGroup")
        if isinstance(bg, dict):
            if bg.get("name") == "flags":
                pn = sp.get("binPropertyName", "")
                try:
                    idx = int(pn)
                    if 0 <= idx < 8:
                        flag_bits[idx] = int(sp.get("value", 0)) if sp.get("value") else 0
                except (ValueError, TypeError):
                    pass
            else:
                sys_props.append({"name": bg.get("name", ""), "members": [sp]})

    flag_val = int("".join(str(b) for b in flag_bits), 2)
    sys_props.append({
        "name": "flags", "members": [{
            "troybinName": "", "troybinType": "ONE_DOUBLE",
            "binGroup": {"name": "flags", "members": [], "structure": "SimpleProperty", "order": 307},
            "binGroupType": "u16", "binPropertyName": "", "binPropertyType": "",
            "defaultValue": 196, "value": flag_val,
        }]
    })

    sys_props.sort(key=lambda x: x["members"][0].get("binGroup", {}).get("order", 0))
    bin_data["system"] = sys_props

    return bin_data
