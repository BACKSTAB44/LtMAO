"""
Value formatting for ReadTroybin.
Converts string property values to typed Python values.
Direct port of FormatInput/FormatNumber/FormatValue/GetStructureData
from _bundle.cjs lines 1109-1430.
"""

import math
import re

INVALID = "INVALID_VALUE"


def format_input(text):
    """Split INI text into non-empty lines."""
    lines = text.replace("\r\n", "\n").split("\n")
    return [r for r in lines if r.strip()]


def format_number(values_str):
    """Split space-separated numbers into list of floats."""
    clean = values_str.strip().strip('"')
    result = []
    for x in clean.split():
        if not x:
            continue
        try:
            result.append(float(x))
        except ValueError:
            # Strip non-numeric trailing garbage
            cleaned = re.sub(r'[^\d.eE+-]', '', x)
            try:
                result.append(float(cleaned)) if cleaned else None
            except ValueError:
                pass
    return result


def format_value(
    values_str, typ, default_assets_path="", update_file_types=False,
    *, texture_extension=".dds", modern=False, value_map=None
):
    """Convert a string value using its schema type and optional enum mapping."""
    if isinstance(value_map, dict):
        clean_value = values_str.strip().strip('"').casefold()
        for source_value, mapped_value in value_map.items():
            if clean_value == str(source_value).casefold():
                return mapped_value

    if typ == "ONE_DOUBLE":
        try:
            v = float(values_str)
            return INVALID if math.isnan(v) else v
        except (ValueError, TypeError):
            return INVALID

    elif typ == "TWO_DOUBLE":
        nums = format_number(values_str)
        return nums if len(nums) == 2 else INVALID

    elif typ == "THREE_DOUBLE":
        nums = format_number(values_str)
        return nums if len(nums) == 3 else INVALID

    elif typ == "FOUR_DOUBLE":
        nums = format_number(values_str)
        return nums if len(nums) == 4 else INVALID

    elif typ == "FIVE_DOUBLE":
        nums = format_number(values_str)
        if len(nums) == 5:
            return nums
        if len(nums) == 4:
            # Missing alpha or time — append default alpha 1.0
            return nums + [1.0]
        return INVALID

    elif typ == "FIVE_DOUBLE_COLOR":
        nums = format_number(values_str)
        if len(nums) != 5:
            return INVALID
        if any(v > 1 for v in nums[1:]):
            nums = [
                nums[0],
                round((nums[1] / 255) * 100) / 100,
                round((nums[2] / 255) * 100) / 100,
                round((nums[3] / 255) * 100) / 100,
                round((nums[4] / 255) * 100) / 100,
            ]
        return nums

    elif typ == "COLOR_DOUBLE":
        nums = format_number(values_str)
        if len(nums) != 4:
            return INVALID
        if any(v > 1 for v in nums):
            nums = [v / 255 for v in nums]
        return nums

    elif typ == "DOUBLE_TO_PRIMITIVE":
        prim_map = {
            "0": "primitiveNone", "1": "primitiveArbitraryQuad", "2": "primitiveRay",
            "3": "primitiveMesh", "4": "primitiveTrail", "5": "primitiveArbitraryTrail",
            "6": "primitiveBeam", "7": "primitivePlanarProjection", "8": "primitiveAttachedMesh",
            "9": "primitiveNone", "10": "primitiveNone", "11": "primitiveAttachedMeshEmpty" if modern else "primitiveNone",
        }
        # Handle float values like "3.0" -> "3"
        clean = values_str.strip()
        if "." in clean:
            try:
                clean = str(int(float(clean)))
            except ValueError:
                pass
        return prim_map.get(clean, INVALID)

    elif typ == "BOOLEAN/INT":
        # Normalize float strings like "0.0" -> "0"
        clean = values_str.strip()
        try:
            fv = float(clean)
            if fv == int(fv):
                clean = str(int(fv))
        except ValueError:
            pass
        if clean == "4": return 4
        if clean in ('"NotWhenHigh"', "3"): return 3
        if clean in ('"High"', '"clamp"', "2"): return 2
        if clean in ('"Medium"', "true", "1"): return 1
        if clean in ('"Low"', "0"): return 0
        try:
            return int(float(clean))
        except (ValueError, TypeError):
            return INVALID

    elif typ == "INT/BOOLEAN":
        clean = values_str.strip()
        try:
            fv = float(clean)
            if fv == int(fv):
                clean = str(int(fv))
        except ValueError:
            pass
        if clean in ("1", "true"): return True
        if clean in ("0", "false"): return False
        return INVALID

    elif typ == "SET_ONE_DOUBLE":
        return 2 if values_str == "1" else INVALID

    elif typ == "STRING_PATH":
        clean = values_str.replace('"', '')
        # Don't double-prefix if path already has a directory structure
        if clean.upper().startswith("DATA/") or clean.upper().startswith("ASSETS/"):
            v = f'"{clean}"'
        else:
            v = f'"{default_assets_path}/{clean}"'
        if update_file_types and texture_extension:
            v = re.sub(
                r"\.(?:tga|dds)(?=[\"']?$)",
                texture_extension,
                v,
                flags=re.IGNORECASE,
            )
        return v

    elif typ == "STRING_NO_EXT":
        return values_str.replace(".troy", "")

    elif typ == "STRING_NO_PATH":
        return values_str

    elif typ == "STRINGS_NO_PATH":
        return values_str.replace('"', "").split()

    elif typ == "TWO_DOUBLE_TO_ONE":
        clean = values_str.strip().strip('"')
        parts = clean.split()
        # Normalize: "1.0" -> "1", "0.0" -> "0"
        norm_parts = []
        for p in parts:
            try:
                fv = float(p)
                if fv == int(fv):
                    norm_parts.append(str(int(fv)))
                else:
                    norm_parts.append(p)
            except ValueError:
                norm_parts.append(p)
        norm = " ".join(norm_parts) if norm_parts else clean

        if clean in ("1", "1.0") or norm in ("1",):
            return 1
        if len(parts) >= 1 and parts[0] in ("1.0", "1"):
            return 1
        if len(parts) >= 2 and parts[1] in ("1.0", "1"):
            return 1
        if clean in ("0", "0.0"):
            return 0
        if len(parts) == 2:
            try:
                return float(parts[0])
            except ValueError:
                return INVALID
        if clean not in ("1", "0", "1.0", "0.0") and len(parts) != 2:
            return INVALID
        return INVALID

    elif typ == "THREE_DOUBLE_TO_TWO":
        nums = format_number(values_str)
        if len(nums) == 2:
            return nums
        if len(nums) == 3 and nums[2] == nums[1]:
            return nums[:2]
        return INVALID

    elif typ == "TWO_DOUBLE_TO_XYZ":
        parts = values_str.split()
        if values_str.strip() in ("1", "1.0"):
            return ["Y", 1.0]
        if len(parts) == 2:
            try:
                axis_val = float(parts[0])
            except ValueError:
                return INVALID
            try:
                val = float(parts[1])
            except ValueError:
                return INVALID
            if axis_val == 0.0:
                return ["X", val]
            elif axis_val == 1.0:
                return ["Y", val]
            else:
                return ["Z", val]
        if values_str.strip() not in ("1", "1.0") and len(parts) != 2:
            return INVALID
        return INVALID

    elif typ == "ENSURE_TWO_DOUBLE":
        nums = format_number(values_str)
        if len(nums) == 2:
            return nums
        if len(nums) == 1:
            return [nums[0], nums[0]]
        return INVALID

    elif typ == "THREE_DOUBLE || ONE_DOUBLE":
        clean_str = values_str.strip().strip('"')
        # Remove trailing garbage like "[Drag]"
        clean_str = re.sub(r'\[.*\]', '', clean_str).strip()
        parts = clean_str.split()
        is_three = len(parts) == 3
        if is_three:
            nums = format_number(clean_str)
            return nums if len(nums) == 3 else INVALID
        try:
            v = float(clean_str)
            return INVALID if math.isnan(v) else v
        except (ValueError, TypeError):
            return INVALID

    elif typ == "ONE_DOUBLE_255_TO_PERCENT":
        try:
            v = round((float(values_str) / 255) * 100) / 100
            return INVALID if math.isnan(v) else v
        except (ValueError, TypeError):
            return INVALID

    return INVALID


def get_structure_data(troybin_array):
    """Analyze section structure of INI text array."""
    entry_start_indices = []
    entry_amount = 0
    system_index = 0
    unknown_index = -1

    for i, row in enumerate(troybin_array):
        if row and row[0] == "[":
            entry_start_indices.append(i)
            entry_amount += 1
            if row == "[System]":
                system_index = i
        if row == "[UNKNOWN_HASHES]" or "UNKNOWN_HASH" in row:
            if unknown_index == -1:
                entry_start_indices.append(i)
                entry_amount += 1
                unknown_index = i

    return {
        "entryAmount": entry_amount,
        "entryStartIndices": entry_start_indices,
        "systemIndex": system_index,
        "unknownIndex": unknown_index,
    }
