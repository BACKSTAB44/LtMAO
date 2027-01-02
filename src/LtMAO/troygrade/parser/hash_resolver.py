"""
Stage 2: Hash resolver + INI writer.
Resolves u32 hashes to property names using ihash dictionary.
Direct port of TroybinConverter ihash/aIhash/getValues/getFixdict/fix/writeini
from _bundle.cjs lines 572-1099.
"""

from functools import lru_cache

from .dictionary import (
    KNOWN_SECTION_NAMES, KNOWN_SECTION_PROPERTIES,
    get_part_group_names, get_part_field_names, get_part_fluid_names,
    get_system_names, get_group_names, get_field_names, get_fluid_names,
)

# Comment marker written only for sections recovered outside the System GroupPart
# list. The converter uses it to display decoded properties without activating
# an emitter that the source binary does not register.
ORPHAN_SECTION_MARKER = ";TROYGRADE_ORPHAN_SECTION=1"


# ── ihash ────────────────────────────────────────────────────────────────────

def ihash(value, ret=0):
    ret = ret & 0xFFFFFFFF
    for ch in value:
        lower = ord(ch.lower())
        ret = (lower + (ret * 65599 & 0xFFFFFFFF)) & 0xFFFFFFFF
    return ret


@lru_cache(maxsize=None)
def _name_terms(names_getter):
    """Precompute each candidate name's share of the hash, once per process.

    ihash(name, seed) == seed * 65599**len(name) + ihash(name), modulo 2**32,
    so matching a section costs one multiply-add per name instead of a walk
    over every character. ``names_getter`` is one of the dictionary lists.
    """
    terms = []
    for name in names_getter():
        for name_entry in (name, f"'{name}"):
            terms.append((
                name_entry,
                pow(65599, len(name_entry), 1 << 32),
                ihash(name_entry),
            ))
    return tuple(terms)


# ── Resolve hashes ───────────────────────────────────────────────────────────

def get_values(entries, sections, names_getter):
    """Find values in entries that match section×name hashes."""
    hash_map = {e["hash"]: e for e in entries}
    terms = _name_terms(names_getter)
    result = []
    for section in sections:
        seed = ihash("*", ihash(section))
        for _, multiplier, name_hash in terms:
            entry = hash_map.get((seed * multiplier + name_hash) & 0xFFFFFFFF)
            if entry is None:
                continue
            val = entry["value"]
            if isinstance(val, list):
                result.append(" ".join(str(x) for x in val))
            else:
                result.append(str(val))
    return result


def fix(entries):
    """Resolve all hashes and group into sections."""
    groups = get_values(entries, ["System"], get_part_group_names)
    fields = get_values(entries, groups, get_part_field_names)
    fluids = get_values(entries, groups, get_part_fluid_names)

    dictionaries = (
        (groups, get_group_names),
        (fields, get_field_names),
        (fluids, get_fluid_names),
        (["System"], get_system_names),
    )

    # The former implementation searched the complete entry array for every
    # candidate hash. Keep the first duplicate (the old linear search did too).
    entries_by_hash = {}
    for entry in entries:
        entries_by_hash.setdefault(entry["hash"], entry)

    values = []
    values_by_group = {}
    values_found = set()

    for sections, names_getter in dictionaries:
        terms = _name_terms(names_getter)
        for section in sections:
            seed = ihash("*", ihash(section))
            # Almost no candidate exists in the file, so reject them inside
            # one comprehension before doing any per-match work.
            present = [
                (name_entry, hash_value)
                for name_entry, multiplier, name_hash in terms
                if (hash_value := (seed * multiplier + name_hash) & 0xFFFFFFFF)
                in entries_by_hash
            ]
            for name_entry, hash_value in present:
                if hash_value in values_found:
                    continue

                group = values_by_group.get(section)
                if group is None:
                    group = {"groupName": section, "properties": []}
                    values_by_group[section] = group
                    values.append(group)

                group["properties"].append({
                    "propertyName": name_entry,
                    "value": entries_by_hash[hash_value]["value"],
                })
                values_found.add(hash_value)

    unknown_hashes = [
        entry for entry in entries if entry["hash"] not in values_found
    ]

    # Second pass: recover dictionary-known properties whose emitter section
    # is absent from [System]. These are displayed in a marked orphan section,
    # not treated as registered emitters by the BIN converter.
    orphan_matches = _resolve_orphan_hashes(unknown_hashes)
    active_sections = {}
    for section in groups + fields + fluids:
        active_sections.setdefault(section.casefold(), section)

    for hash_value, (candidate_section, property_name) in orphan_matches.items():
        section = active_sections.get(candidate_section.casefold(), candidate_section)
        group = values_by_group.get(section)
        is_orphan = section.casefold() not in active_sections
        if group is None:
            group = {
                "groupName": section,
                "properties": [],
                "isOrphan": is_orphan,
            }
            values_by_group[section] = group
            values.append(group)
        elif is_orphan:
            group["isOrphan"] = True

        group["properties"].append({
            "propertyName": property_name,
            "value": entries_by_hash[hash_value]["value"],
        })
        values_found.add(hash_value)

    unknown_hashes = [
        entry for entry in entries if entry["hash"] not in values_found
    ]
    return {"values": values, "unknownHashes": unknown_hashes}


@lru_cache(maxsize=1)
def _orphan_section_seeds():
    """Index the known section names by their Troybin hash seed."""
    seeds = {}
    for section in KNOWN_SECTION_NAMES:
        section_key = section.casefold()
        seed = ihash("*", ihash(section))
        seeds.setdefault(seed, {}).setdefault(section_key, section)
    for section in KNOWN_SECTION_PROPERTIES:
        section_key = section.casefold()
        seed = ihash("*", ihash(section))
        seeds.setdefault(seed, {}).setdefault(section_key, section)
    return {
        seed: tuple(section_names.items())
        for seed, section_names in seeds.items()
    }


@lru_cache(maxsize=1)
def _orphan_inverse_terms():
    """Precompute inverse property-hash terms for fast orphan lookups.

    Troybin hashing is linear in the section seed:
        hash = seed * 65599**len(name) + ihash(name)  (mod 2**32)

    Because 65599 is odd, each multiplier has a modular inverse. An unknown
    hash can therefore be tested against the small section-seed index without
    scanning every property name for every possible section.
    """
    modulus = 1 << 32
    terms = {}
    for names_getter in (get_group_names, get_field_names, get_fluid_names):
        for name_entry, multiplier, name_hash in _name_terms(names_getter):
            terms.setdefault(
                name_entry,
                (pow(multiplier, -1, modulus), name_hash),
            )

    # Include corpus-confirmed names even if a future dictionary edit removes
    # one of them from its generated property family.
    for property_names in KNOWN_SECTION_PROPERTIES.values():
        for property_name in property_names:
            for name_entry in (property_name, f"'{property_name}"):
                multiplier = pow(65599, len(name_entry), modulus)
                terms.setdefault(
                    name_entry,
                    (pow(multiplier, -1, modulus), ihash(name_entry)),
                )

    return tuple(
        (name_entry, inverse_multiplier, name_hash)
        for name_entry, (inverse_multiplier, name_hash) in terms.items()
    )


def _resolve_orphan_hashes(unknown_hashes):
    """Resolve hashes against known, but unregistered, Troy sections.

    Only exact dictionary or corpus-confirmed candidates are considered. A
    hash is accepted only when it identifies one distinct section/property
    pair; ambiguous and genuinely unknown hashes remain untouched.
    """
    if not unknown_hashes:
        return {}

    section_seeds = _orphan_section_seeds()
    terms = _orphan_inverse_terms()
    resolved = {}
    modulus_mask = 0xFFFFFFFF

    for entry in unknown_hashes:
        hash_value = entry["hash"] & modulus_mask
        matches = {}

        for name_entry, inverse_multiplier, name_hash in terms:
            seed = ((hash_value - name_hash) * inverse_multiplier) & modulus_mask
            for section_key, section_name in section_seeds.get(seed, ()):
                matches.setdefault((section_key, name_entry), section_name)

        # Exact corpus-confirmed pairs are also checked directly. This guards
        # against future dictionary generator changes without adding overrides
        # for individual hash values.
        for section, property_names in KNOWN_SECTION_PROPERTIES.items():
            seed = ihash("*", ihash(section))
            section_key = section.casefold()
            for property_name in property_names:
                for name_entry in (property_name, f"'{property_name}"):
                    if ihash(name_entry, seed) == hash_value:
                        matches.setdefault((section_key, name_entry), section)

        if len(matches) == 1:
            (section_key, name_entry), section_name = next(iter(matches.items()))
            resolved[hash_value] = (section_name, name_entry)

    return resolved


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
        if group.get("isOrphan"):
            output.append(f"{ORPHAN_SECTION_MARKER}\r\n")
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
