"""
Stage 2: Hash resolver + INI writer.
Resolves u32 hashes to property names using ihash dictionary.
Direct port of TroybinConverter ihash/aIhash/getValues/getFixdict/fix/writeini
from _bundle.cjs lines 572-1099.
"""

from .dictionary import (
    get_part_group_names, get_part_field_names, get_part_fluid_names,
    get_system_names, get_group_names, get_field_names, get_fluid_names,
)


# ── ihash ────────────────────────────────────────────────────────────────────

def ihash(value, ret=0):
    ret = ret & 0xFFFFFFFF
    for ch in value:
        lower = ord(ch.lower())
        ret = (lower + (ret * 65599 & 0xFFFFFFFF)) & 0xFFFFFFFF
    return ret


def a_ihash(sections, names):
    comments = ["", "'"]
    result = []
    for section in sections:
        section_hash = ihash("*", ihash(section))
        for name in names:
            for c in comments:
                name_entry = f"{c}{name}"
                ret = ihash(name_entry, section_hash)
                result.append({
                    "section": section,
                    "nameEntry": name_entry,
                    "ret": ret,
                })
    return result


# ── Resolve hashes ───────────────────────────────────────────────────────────

def get_values(entries, sections, names):
    """Find values in entries that match section×name hashes."""
    h = a_ihash(sections, names)
    hash_map = {e["hash"]: e for e in entries}
    result = []
    for item in h:
        if item["ret"] in hash_map:
            val = hash_map[item["ret"]]["value"]
            if isinstance(val, str):
                result.append(val)
            elif isinstance(val, (int, float)):
                result.append(str(val) if isinstance(val, int) else str(val))
            elif isinstance(val, list):
                result.append(" ".join(str(x) for x in val))
            else:
                result.append(str(val))
    return result


def get_fixdict(entries):
    """Build the full resolution dictionary from entries."""
    groups = get_values(entries, ["System"], get_part_group_names())
    fields = get_values(entries, groups, get_part_field_names())
    fluids = get_values(entries, groups, get_part_fluid_names())

    dictionary = [
        {"sections": groups, "names": get_group_names()},
        {"sections": fields, "names": get_field_names()},
        {"sections": fluids, "names": get_fluid_names()},
        {"sections": ["System"], "names": get_system_names()},
    ]

    result = []
    for dic in dictionary:
        for entry in a_ihash(dic["sections"], dic["names"]):
            result.append(entry)

    return result


def fix(entries):
    """Resolve all hashes and group into sections."""
    fixd = get_fixdict(entries)

    values = []
    unknown_hashes = []
    values_found = set()

    for fd in fixd:
        matching = None
        for e in entries:
            if e["hash"] == fd["ret"]:
                matching = e
                break

        if matching is not None and fd["ret"] not in values_found:
            prop = {"propertyName": fd["nameEntry"], "value": matching["value"]}

            # Find or create group
            group_idx = None
            for i, g in enumerate(values):
                if g["groupName"] == fd["section"]:
                    group_idx = i
                    break

            if group_idx is None:
                values.append({"groupName": fd["section"], "properties": [prop]})
            else:
                values[group_idx]["properties"].append(prop)

            values_found.add(fd["ret"])

    # Collect unresolved hashes
    for e in entries:
        if e["hash"] not in values_found:
            unknown_hashes.append(e)

    return {"values": values, "unknownHashes": unknown_hashes}


# ── INI writer ───────────────────────────────────────────────────────────────

def _natsort_key(s):
    """Natural sort key for strings with numbers."""
    import re
    parts = re.split(r'(\d+)', s)
    return [int(p) if p.isdigit() else p.lower() for p in parts]


def write_value(name, value):
    if isinstance(value, str):
        try:
            float(value)
            return f"{name}={value}\r\n"
        except ValueError:
            return f'{name}="{value}"\r\n'
    elif isinstance(value, (int, float)):
        return f"{name}={value}\r\n"
    elif isinstance(value, bool):
        return f"{name}={value}\r\n"
    elif isinstance(value, list):
        parts = " ".join(str(v) for v in value)
        return f"{name}={parts}\r\n"
    return f"{name}={value}\r\n"


def write_ini(troybin_data):
    """Write resolved troybin data as INI text."""
    output = ""

    # Sort groups by name (natural sort)
    sorted_values = sorted(troybin_data["values"], key=lambda g: _natsort_key(g["groupName"]))

    for group in sorted_values:
        output += f'[{group["groupName"]}]\r\n'
        sorted_props = sorted(group["properties"], key=lambda p: _natsort_key(p["propertyName"]))
        for prop in sorted_props:
            output += write_value(prop["propertyName"], prop["value"])
        output += "\r\n"

    if troybin_data["unknownHashes"]:
        output += "[UNKNOWN_HASHES]\r\n"
        for unk in troybin_data["unknownHashes"]:
            output += write_value(unk["hash"], unk["value"])

    return output


# ── Main entry point ─────────────────────────────────────────────────────────

def resolve_and_write_ini(entries):
    """Takes parsed binary entries, resolves hashes, returns INI text."""
    fixed = fix(entries)
    return write_ini(fixed)
