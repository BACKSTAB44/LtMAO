"""Troygrade parser and conversion backend.

The parser/conversion modules in this package are based on the MIT-licensed
RitoShark/troybin2bin Python port of Leischii's TroybinConverter/MigrationTool.
See NOTICE.txt for the upstream notice.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Union

from .parser.binary_reader import read_troybin_binary
from .parser.hash_resolver import resolve_and_write_ini
from .converter.read_troybin import read_troybin, _load_modern_values
from .converter.update_emitters import update_emitters
from .converter.create_bin import create_bin
from .converter.write_bin import write_bin

BytesLike = Union[bytes, bytearray, memoryview]


def compact_integral_floats(text: str) -> str:
    """Strip insignificant trailing decimal zeroes from standalone numbers."""
    if not isinstance(text, str):
        raise TypeError("TROY text must be a string.")

    def trim_fraction(match):
        integer, fraction = match.groups()
        fraction = fraction.rstrip("0")
        return f"{integer}.{fraction}" if fraction else integer

    return re.sub(r"(?<![\w.+-])([+-]?\d+)\.(\d+)(?![\w.])", trim_fraction, text)

def decode_troybin(data: BytesLike) -> str:
    """Decode .troybin bytes into the readable Troygrade .TROY representation."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise TypeError("Troybin input must be bytes.")
    raw = bytes(data)
    if not raw:
        raise ValueError("The .troybin file is empty.")
    return resolve_and_write_ini(read_troybin_binary(raw))


def convert_troy_text(
    troy_text: str,
    filename: str,
    *,
    assets_path: str = "Assets/Particles",
    file_path: str = "",
    update_file_types: bool = True,
) -> str:
    """Convert readable .TROY text to BIN using current Troygrade upgrades."""
    if not isinstance(troy_text, str):
        raise TypeError("TROY preview must be text.")
    if not troy_text.strip():
        raise ValueError("The TROY data is empty.")

    name = Path(filename).name
    name = os.path.splitext(name)[0]
    values_override = _load_modern_values()
    data = read_troybin(
        assets_path,
        False,
        troy_text,
        name + ".txt",
        update_file_types,
        values_override=values_override,
        texture_extension=".tex",
    )
    data["emitters"] = update_emitters(data["emitters"])
    structure = create_bin(data, file_path, modern=True)
    return write_bin(structure, file_path)


def output_path_for(source_path: str, output_dir: str, output_kind: str) -> str:
    source = Path(source_path)
    if output_kind == "troy":
        extension = ".troy"
    elif output_kind == "bin":
        extension = ".bin.py"
    else:
        raise ValueError(f"Unsupported Troygrade output kind: {output_kind}")
    return str(Path(output_dir) / (source.stem + extension))


def convert_file(
    source_path: str,
    output_path: str,
    *,
    output_kind: str = "bin",
    assets_path: str = "Assets/Particles",
    file_path: str = "",
) -> str:
    """Convert one .troybin file, write the requested output, return its path."""
    source = Path(source_path)
    if not source.is_file():
        raise FileNotFoundError(str(source))
    raw = source.read_bytes()

    if output_kind == "troy":
        output = compact_integral_floats(decode_troybin(raw))
    elif output_kind == "bin":
        preview = decode_troybin(raw)
        output = convert_troy_text(
            preview,
            source.name,
            assets_path=assets_path,
            file_path=file_path,
        )
    else:
        raise ValueError(f"Unsupported Troygrade output kind: {output_kind}")

    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(output, encoding="utf-8", newline="")
    return str(target)
