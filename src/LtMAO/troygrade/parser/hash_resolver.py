"""
Stage 2: Hash resolver + INI writer.
Resolves u32 hashes to property names using ihash dictionary.
Direct port of TroybinConverter ihash/aIhash/getValues/getFixdict/fix/writeini
from _bundle.cjs lines 572-1099.
"""

from functools import lru_cache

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


@lru_cache(maxsize=128)
def _a_ihash_pairs(sections, names):
    """Return immutable hash candidates, cached for repeated VFX schemas."""
    comments = ("", "'")
    result = []
    for section in sections:
        section_hash = ihash("*", ihash(section))
        for name in names:
            for comment in comments:
                name_entry = f"{comment}{name}"
                result.append((section, name_entry, ihash(name_entry, section_hash)))
    return tuple(result)


def a_ihash(sections, names):
    # Preserve the original public result shape for callers outside this module.
    return [
        {"section": section, "nameEntry": name_entry, "ret": hash_value}
        for section, name_entry, hash_value in _a_ihash_pairs(
            tuple(sections), tuple(names)
        )
    ]


# ── Resolve hashes ───────────────────────────────────────────────────────────

def get_values(entries, sections, names):
    """Find values in entries that match section×name hashes."""
    hash_map = {e["hash"]: e for e in entries}
    result = []
    for _, _, hash_value in _a_ihash_pairs(tuple(sections), tuple(names)):
        if hash_value in hash_map:
            val = hash_map[hash_value]["value"]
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
        result.extend(
            {"section": section, "nameEntry": name_entry, "ret": hash_value}
            for section, name_entry, hash_value in _a_ihash_pairs(
                tuple(dic["sections"]), tuple(dic["names"])
            )
        )

    return result


def fix(entries):
    """Resolve all hashes and group into sections."""
    groups = get_values(entries, ["System"], get_part_group_names())
    fields = get_values(entries, groups, get_part_field_names())
    fluids = get_values(entries, groups, get_part_fluid_names())

    dictionaries = (
        {"sections": groups, "names": get_group_names()},
        {"sections": fields, "names": get_field_names()},
        {"sections": fluids, "names": get_fluid_names()},
        {"sections": ["System"], "names": get_system_names()},
    )

    # The former implementation searched the complete entry array for every
    # candidate hash. Keep the first duplicate (the old linear search did too).
    entries_by_hash = {}
    for entry in entries:
        entries_by_hash.setdefault(entry["hash"], entry)

    values = []
    values_by_group = {}
    values_found = set()

    for dictionary in dictionaries:
        for section, name_entry, hash_value in _a_ihash_pairs(
            tuple(dictionary["sections"]), tuple(dictionary["names"])
        ):
            matching = entries_by_hash.get(hash_value)
            if matching is None or hash_value in values_found:
                continue

            group = values_by_group.get(section)
            if group is None:
                group = {"groupName": section, "properties": []}
                values_by_group[section] = group
                values.append(group)

            group["properties"].append({
                "propertyName": name_entry,
                "value": matching["value"],
            })
            values_found.add(hash_value)

    unknown_hashes = [
        entry for entry in entries if entry["hash"] not in values_found
    ]
    return {"values": values, "unknownHashes": unknown_hashes}


# ── INI writer ───────────────────────────────────────────────────────────────

@lru_cache(maxsize=8192)
def _natsort_key(s):
    """Natural sort key, cached because property names repeat across files."""
    import re
    parts = re.split(r'(\d+)', s)
    return tuple(int(p) if p.isdigit() else p.lower() for p in parts)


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
    output = []

    # Sort groups by name (natural sort).
    sorted_values = sorted(
        troybin_data["values"],
        key=lambda group: _natsort_key(group["groupName"]),
    )

    for group in sorted_values:
        output.append(f'[{group["groupName"]}]\r\n')
        sorted_props = sorted(
            group["properties"],
            key=lambda prop: _natsort_key(prop["propertyName"]),
        )
        output.extend(
            write_value(prop["propertyName"], prop["value"])
            for prop in sorted_props
        )
        output.append("\r\n")

    if troybin_data["unknownHashes"]:
        output.append("[UNKNOWN_HASHES]\r\n")
        output.extend(
            write_value(unknown["hash"], unknown["value"])
            for unknown in troybin_data["unknownHashes"]
        )

    return "".join(output)


# ── Main entry point ─────────────────────────────────────────────────────────

def resolve_and_write_ini(entries):
    """Takes parsed binary entries, resolves hashes, returns INI text."""
    fixed = fix(entries)
    return write_ini(fixed)
