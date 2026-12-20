#!/usr/bin/env python3
"""Validate structured, non-vendored resources shipped in the repository."""

from __future__ import annotations

import gzip
import json
import sys
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
IGNORED_DIRS = {".git", "cpy", "__pycache__"}
JSON_GZIP_SUFFIX = ".json.gz"


def iter_repository_files():
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(ROOT)
        if any(part in IGNORED_DIRS for part in relative.parts):
            continue
        yield path


def validate_file(path: Path) -> None:
    name = path.name.lower()
    suffix = path.suffix.lower()

    if name.endswith(JSON_GZIP_SUFFIX):
        with gzip.open(path, "rt", encoding="utf-8") as source:
            json.load(source)
    elif suffix == ".json":
        with path.open("r", encoding="utf-8-sig") as source:
            json.load(source)
    elif suffix in {".xml", ".xsd", ".wwu", ".wproj"}:
        ET.parse(path)
    elif suffix == ".toml" or name == "cargo.lock":
        with path.open("rb") as source:
            tomllib.load(source)


def main() -> int:
    checked = 0
    failures = []

    for path in iter_repository_files():
        name = path.name.lower()
        suffix = path.suffix.lower()
        if not (
            name.endswith(JSON_GZIP_SUFFIX)
            or suffix in {".json", ".xml", ".xsd", ".wwu", ".wproj", ".toml"}
            or name == "cargo.lock"
        ):
            continue

        checked += 1
        try:
            validate_file(path)
        except Exception as error:  # report every broken resource in one CI run
            relative = path.relative_to(ROOT).as_posix()
            failures.append((relative, error))

    if failures:
        for relative, error in failures:
            print(f"INVALID {relative}: {type(error).__name__}: {error}", file=sys.stderr)
        print(f"Validated {checked} structured resources; {len(failures)} failed.")
        return 1

    print(f"Validated {checked} structured resource files successfully.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
