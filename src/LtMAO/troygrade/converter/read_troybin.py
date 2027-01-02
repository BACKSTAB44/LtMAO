"""
Stage 3: ReadTroybin — maps INI properties to bin definitions.
Direct port of ReadTroybin from _bundle.cjs lines 12296-12672.
"""

import json
import os
import re
from functools import lru_cache

from ..format_value import format_input, format_value, get_structure_data, INVALID

from ..clone import clone
from ..parser.hash_resolver import ORPHAN_SECTION_MARKER


# ── Load values.json ─────────────────────────────────────────────────────────

_VALUES = None

def _load_values():
    global _VALUES
    if _VALUES is not None:
        return _VALUES
    # Handle PyInstaller bundled path
    base = getattr(__import__('sys'), '_MEIPASS', None)
    if base is None:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    path = os.path.join(base, "values.json")
    with open(path) as f:
        raw = json.load(f)

    groups = raw.get("groups", {})

    def resolve_group(gid):
        """Resolve a group ID to its full object."""
        if not gid or gid not in groups:
            return {"name": "", "structure": "", "order": 0, "hasMembers": False, "members": []}
        bg = clone(groups[gid])
        # Restore members as list (CreateBin checks len > 0)
        if bg.get("hasMembers"):
            bg.setdefault("members", bg.get("members", ["__has_members__"]))
            if not bg["members"]:
                bg["members"] = ["__has_members__"]
        else:
            bg.setdefault("members", [])
        return bg

    def expand_entry(e):
        """Expand slim entry back to full format."""
        bg = resolve_group(e.get("bg", ""))

        result = {
            "troybinName": e.get("tn", ""),
            "troybinType": e.get("tt", ""),
            "binGroup": bg,
            "binGroupType": e.get("bgt", ""),
            "binPropertyName": e.get("bpn", ""),
            "binPropertyType": e.get("bpt", ""),
        }
        if "up" in e:
            result["upgradeType"] = e["up"]
        if "dv" in e:
            result["defaultValue"] = e["dv"]
        if "sv" in e and e["sv"]:
            sv = []
            for item in e["sv"]:
                if isinstance(item, str) and item in groups:
                    sv.append(resolve_group(item))
                else:
                    sv.append(item)
            result["simpleValue"] = sv
        return result

    _VALUES = {
        "eValues": [expand_entry(e) for e in raw.get("eValues", [])],
        "pValues": [expand_entry(e) for e in raw.get("pValues", [])],
        "fValues": [expand_entry(e) for e in raw.get("fValues", [])],
        "systemValues": [expand_entry(e) for e in raw.get("systemValues", [])],
        "others": [expand_entry(e) for e in raw.get("others", [])],
    }
    return _VALUES


# Current Leischii Troygrade mappings are stored as a compact group graph.
# Keep this separate from the RitoShark legacy table so the fallback remains
# reproducible and does not inherit current-schema changes.
_MODERN_VALUES = None


def _load_modern_values():
    global _MODERN_VALUES
    if _MODERN_VALUES is not None:
        return _MODERN_VALUES

    base = getattr(__import__('sys'), "_MEIPASS", None)
    if base is None:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    path = os.path.join(base, "values_modern.json")
    with open(path, encoding="utf-8") as source:
        raw = json.load(source)

    group_source = raw.get("groups", {})
    group_cache = {}

    def resolve_group(group_id):
        if not group_id or group_id not in group_source:
            return {}
        if group_id in group_cache:
            return group_cache[group_id]

        source_group = group_source[group_id]
        group = {
            key: clone(value)
            for key, value in source_group.items()
            if key != "parent"
        }
        group_cache[group_id] = group

        parent = source_group.get("parent")
        if isinstance(parent, list):
            group["parent"] = [resolve_group(parent_id) for parent_id in parent]
        elif parent:
            group["parent"] = resolve_group(parent)
        return group

    def expand_entry(entry):
        expanded = {
            key: clone(value)
            for key, value in entry.items()
            if key not in ("bg", "sv")
        }
        expanded["binGroup"] = resolve_group(entry.get("bg"))
        if "sv" in entry and entry["sv"]:
            simple_value = []
            for item in entry["sv"]:
                if isinstance(item, dict) and set(item) == {"group"}:
                    simple_value.append(resolve_group(item["group"]))
                else:
                    simple_value.append(clone(item))
            expanded["simpleValue"] = simple_value
        return expanded

    _MODERN_VALUES = {
        category: [expand_entry(entry) for entry in raw.get(category, [])]
        for category in ("eValues", "pValues", "fValues", "systemValues", "others")
    }
    return _MODERN_VALUES


@lru_cache(maxsize=8192)
def _natsort_key(s):
    parts = re.split(r'(\d+)', s)
    return tuple(int(p) if p.isdigit() else p.lower() for p in parts)


def _index_values(items):
    """Index mapping rows by name, preserving the original first-match rule."""
    result = {}
    for item in items:
        name = item.get("troybinName", "")
        if name and name not in result:
            result[name] = item
    return result


# ── ReadTroybin ──────────────────────────────────────────────────────────────

def read_troybin(
    default_assets_path, names_only, original_troybin, output_filename,
    update_file_types, *, values_override=None, texture_extension=".dds"
):
    values = values_override if values_override is not None else _load_values()
    system_index = _index_values(values["systemValues"])
    e_index = _index_values(values["eValues"])
    p_index = _index_values(values["pValues"])
    f_index = _index_values(values["fValues"])
    other_index = _index_values(values["others"])
    system_special = [
        item for item in values["systemValues"]
        if item.get("troybinName") in ("GroupPart", "GroupPartImportance", "GroupPartType")
    ]
    field_markers = (
        "field-accel-", "field-attract-", "field-drag-",
        "field-noise-", "field-orbit-",
    )

    troybin_array = format_input(original_troybin)
    struct_data = get_structure_data(troybin_array)

    # Parse sections — use absolute indices from the original array
    system = None
    unknown = None
    troybin_entries = []

    indices = struct_data["entryStartIndices"]

    for i in range(struct_data["entryAmount"]):
        is_unknown = (struct_data["unknownIndex"] != -1 and
                      struct_data["unknownIndex"] == indices[i])

        start = indices[i]
        end = indices[i + 1] if i + 1 < len(indices) else len(troybin_array)

        entry_name = "UNKNOWN_HASHES" if is_unknown else troybin_array[start].replace("[", "").replace("]", "").replace("'", "")

        # Skip section header for non-unknown entries
        props_start = start if is_unknown else start + 1
        props = troybin_array[props_start:end]
        is_orphan = any(prop.strip() == ORPHAN_SECTION_MARKER for prop in props)
        if is_orphan:
            props = [prop for prop in props if prop.strip() != ORPHAN_SECTION_MARKER]

        entry = {
            "name": entry_name,
            "properties": sorted(props, key=lambda a: _natsort_key(a.split("=")[0].replace("'", ""))),
            "isOrphan": is_orphan,
        }

        if entry_name == "System":
            system = entry
        elif entry_name == "UNKNOWN_HASHES":
            unknown = entry
        else:
            troybin_entries.append(entry)

    # Append system at end so GroupPart entries find all emitters already added
    # JS: troybinEntries.push(unknown.length ? (system, unknown) : system)
    if unknown and unknown.get("properties"):
        troybin_entries.append(unknown)
    if system:
        troybin_entries.append(system)

    troybin_data = {
        "fileName": output_filename.replace(".txt", ""),
        "emitters": [],
        "system": [],
        "unknown": [],
    }
    emitter_index_by_name = {}
    emitter_index_by_order = {}
    unknown_seen = set()

    def add_unknown(value):
        if value not in unknown_seen:
            unknown_seen.add(value)
            troybin_data["unknown"].append(value)

    # Process each entry
    for entry in troybin_entries:
        is_system = entry["name"] == "System"
        is_unknown_section = entry["name"] == "UNKNOWN_HASHES"

        emitter = {
            "isMultiUseEntry": [],
            "name": entry["name"],
            "properties": [],
            "order": 0,
            "isSimple": False,
            "needsChanges": False,
            "isOrphan": entry.get("isOrphan", False),
        }

        needs_changes = False

        for prop_str in entry.get("properties", []):
            assigned_property = {"value": None}
            emitter_name_index = -1
            entry_found = False

            parts = prop_str.split("=", 1)
            if len(parts) < 2:
                continue
            property_name = parts[0]
            property_value_part = parts[1]

            # Check for disabled field markers
            is_disabled_field = any(marker in property_name for marker in field_markers)

            if not is_unknown_section and (not property_name or property_name[0] != "'" or is_disabled_field):
                if is_system:
                    for sv in system_special:
                        tn = sv.get("troybinName", "")
                        if tn == "GroupPart":
                            if ("GroupPart" in property_name and
                                "Importance" not in property_name and
                                "Type" not in property_name):
                                try:
                                    emitter_order_value = int(property_name.replace("GroupPart", ""))
                                except ValueError:
                                    continue
                                assigned_property = dict(sv)
                                entry_found = True
                                clean_val = property_value_part.replace('"', '')
                                emitter_name_index = emitter_index_by_name.get(clean_val, -1)
                                if emitter_name_index != -1:
                                    em = troybin_data["emitters"][emitter_name_index]
                                    if em["order"] != 0:
                                        em["isMultiUseEntry"].append(emitter_order_value)
                                    else:
                                        em["order"] = emitter_order_value
                                        emitter_index_by_order.setdefault(emitter_order_value, emitter_name_index)

                        elif tn == "GroupPartImportance":
                            if "GroupPart" in property_name and "Importance" in property_name:
                                try:
                                    emitter_value = int(property_name.replace("GroupPart", "").replace("Importance", ""))
                                except ValueError:
                                    continue
                                assigned_property = dict(sv)
                                entry_found = True
                                emitter_name_index = emitter_index_by_order.get(emitter_value, -1)

                        elif tn == "GroupPartType":
                            if "GroupPart" in property_name and "Type" in property_name:
                                if property_value_part == '"Simple"':
                                    entry_found = True
                                    try:
                                        emitter_value = int(property_name.replace("GroupPart", "").replace("Type", ""))
                                    except ValueError:
                                        continue
                                    emitter_name_index = emitter_index_by_order.get(emitter_value, -1)
                                    # Set isSimple directly here instead of relying on needs_changes
                                    if emitter_name_index != -1:
                                        troybin_data["emitters"][emitter_name_index]["needsChanges"] = True
                                        troybin_data["emitters"][emitter_name_index]["isSimple"] = True

                    if not entry_found:
                        system_value = system_index.get(property_name)
                        if system_value is not None:
                            assigned_property = dict(system_value)
                            entry_found = True

                elif property_name and property_name[0] == "e":
                    ev = e_index.get(property_name)
                    if ev is not None:
                        assigned_property = dict(ev)
                        entry_found = True
                        if property_name == "e-life" and property_value_part == "-1":
                            needs_changes = True

                elif property_name and (property_name[0] == "f" or
                    (len(property_name) > 1 and property_name[0] == "'" and property_name[1] == "f")):
                    check_name = property_name[1:] if property_name[0] == "'" else property_name
                    fv = f_index.get(property_name) or f_index.get(check_name)
                    if fv is not None:
                        assigned_property = dict(fv)
                        entry_found = True
                        if any(marker in property_name for marker in field_markers):
                            needs_changes = True
                        if property_name[0] == "'":
                            assigned_property["definitionId"] = True
                    if not entry_found and property_name.startswith("flag-"):
                        pv = p_index.get(property_name)
                        if pv is not None:
                            assigned_property = dict(pv)
                            entry_found = True

                elif property_name and property_name[0] in ("p", "P"):
                    pv = p_index.get(property_name)
                    if pv is not None:
                        assigned_property = dict(pv)
                        entry_found = True

                else:
                    ov = other_index.get(property_name)
                    if ov is not None:
                        assigned_property = dict(ov)
                        entry_found = True
                    elif property_name.startswith("MaterialOverride"):
                        # Numbered material-override fields share the same
                        # schema template: MaterialOverride1BlendMode maps to
                        # MaterialOverrideBlendMode, with "1" identifying the
                        # VfxMaterialOverrideDefinitionData record.
                        match = re.fullmatch(
                            r"MaterialOverride(\d+)([A-Za-z][A-Za-z0-9]*)",
                            property_name,
                        )
                        if match:
                            definition_id, field_name = match.groups()
                            template_name = f"MaterialOverride{field_name}"
                            ov = other_index.get(template_name)
                            if ov is not None:
                                assigned_property = dict(ov)
                                assigned_property["definitionId"] = definition_id
                                entry_found = True
                                needs_changes = True

            # Check for complex GroupPartType (case insensitive)
            is_complex = ("GroupPart" in property_name and "Type" in property_name and
                          property_value_part.lower() == '"complex"')

            # Track unknowns
            if not assigned_property.get("binGroup") and not needs_changes and not is_complex:
                text = property_name if names_only else f"{entry['name']}: {property_name} = {property_value_part}"
                add_unknown(text)

            if not entry_found and not is_complex:
                text = property_name if names_only else f"{entry['name']}: {property_name} = {property_value_part}"
                add_unknown(text)

            # Format the value and create property object
            formatted_value = None
            if assigned_property.get("troybinName") or needs_changes:
                if assigned_property.get("troybinName"):
                    formatted_value = format_value(
                        property_value_part, assigned_property.get("troybinType", ""),
                        default_assets_path, update_file_types,
                        texture_extension=texture_extension,
                        modern=values_override is not None,
                        value_map=assigned_property.get("valueMap"),
                    )

                    if formatted_value == INVALID and assigned_property.get("simpleValue"):
                        sv = assigned_property["simpleValue"]
                        sv_type = sv[0] if isinstance(sv, list) and sv else ""
                        if sv_type:
                            formatted_value = format_value(
                                property_value_part, sv_type,
                                default_assets_path, update_file_types,
                                texture_extension=texture_extension,
                                modern=values_override is not None,
                                value_map=assigned_property.get("valueMap"),
                            )

                    # Additional fallback: try common format types if still invalid
                    if formatted_value == INVALID:
                        for fallback_type in ["THREE_DOUBLE", "TWO_DOUBLE", "FOUR_DOUBLE", "ONE_DOUBLE", "STRING_NO_PATH"]:
                            if fallback_type == assigned_property.get("troybinType"):
                                continue
                            formatted_value = format_value(
                                property_value_part, fallback_type,
                                default_assets_path, update_file_types,
                                texture_extension=texture_extension,
                                modern=values_override is not None,
                                value_map=assigned_property.get("valueMap"),
                            )
                            if formatted_value != INVALID:
                                break

                prop_obj = {
                    "troybinName": assigned_property.get("troybinName", ""),
                    "troybinType": assigned_property.get("troybinType", ""),
                    "binGroup": assigned_property.get("binGroup"),
                    "binGroupType": assigned_property.get("binGroupType", ""),
                    "binPropertyName": assigned_property.get("binPropertyName", ""),
                    "binPropertyType": assigned_property.get("binPropertyType", ""),
                    "defaultValue": assigned_property.get("defaultValue"),
                    "simpleValue": assigned_property.get("simpleValue"),
                    "value": formatted_value,
                    "definitionId": assigned_property.get("definitionId"),
                    "upgradeType": assigned_property.get("upgradeType"),
                    "simpleEmitter": assigned_property.get("simpleEmitter", False),
                }

                if formatted_value is not None and formatted_value != INVALID:
                    if is_system:
                        if emitter_name_index != -1:
                            if needs_changes:
                                troybin_data["emitters"][emitter_name_index]["needsChanges"] = True
                                troybin_data["emitters"][emitter_name_index]["isSimple"] = True
                                needs_changes = False
                            else:
                                troybin_data["emitters"][emitter_name_index]["properties"].append(
                                    prop_obj)
                        else:
                            troybin_data["system"].append(prop_obj)
                    else:
                        if needs_changes:
                            emitter["needsChanges"] = True
                            needs_changes = False
                        emitter["properties"].append(prop_obj)
                else:
                    text = (f"{property_name} (unexpected amount of values)" if names_only
                            else f"{entry['name']}: {property_name} = {property_value_part}")
                    add_unknown(text)

        if not is_system:
            if emitter.get("isOrphan"):
                add_unknown(
                    f"Recovered orphan section [{emitter['name']}] was decoded for inspection "
                    "but not emitted to BIN because it is not registered in [System]."
                )
            else:
                emitter_index = len(troybin_data["emitters"])
                troybin_data["emitters"].append(emitter)
                emitter_index_by_name.setdefault(emitter["name"], emitter_index)
                if emitter.get("order"):
                    emitter_index_by_order.setdefault(emitter["order"], emitter_index)

    return troybin_data
