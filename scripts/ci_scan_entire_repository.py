#!/usr/bin/env python3
"""Deep, tracked-file audit for every file in this repository checkout."""

from __future__ import annotations

import base64
import csv
import gzip
import hashlib
import io
import json
import re
import ssl
import subprocess
import sys
import tokenize
import tomllib
import zipfile
import xml.etree.ElementTree as ET
from collections import Counter
from email.parser import Parser
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath

import pefile
import yaml
from PIL import Image, ImageSequence


ROOT = Path(__file__).resolve().parents[1]
SITE_PACKAGES = ROOT / "cpy" / "Lib" / "site-packages"
IMAGE_SUFFIXES = {".png", ".gif", ".webp", ".ico"}
PE_SUFFIXES = {".exe", ".dll", ".pyd"}
XML_SUFFIXES = {".xml", ".xsd", ".wwu", ".wproj"}
TEXT_SUFFIXES = {
    ".txt", ".md", ".mel", ".bat", ".js", ".rs", ".yml", ".yaml",
    ".toml", ".pth", ".typed",
}
failures: list[tuple[str, str]] = []
counts: Counter[str] = Counter()
notes: Counter[str] = Counter()


def fail(path: str, error: BaseException | str) -> None:
    failures.append((path, str(error)))


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig")


def tracked_files() -> list[str]:
    result = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=ROOT,
        check=True,
        stdout=subprocess.PIPE,
    )
    return [item.decode("utf-8") for item in result.stdout.split(b"\0") if item]


def check_mel(path: Path, text: str) -> None:
    """Lexically validate MEL quotes, comments, substitutions and delimiters."""
    stack: list[tuple[str, int]] = []
    pairs = {")": "(", "]": "[", "}": "{"}
    in_string = False
    in_line_comment = False
    in_block_comment = False
    in_backtick = False
    line = 1
    i = 0

    while i < len(text):
        ch = text[i]
        nxt = text[i + 1] if i + 1 < len(text) else ""

        if ch == "\n":
            line += 1
            in_line_comment = False
            i += 1
            continue

        if in_line_comment:
            i += 1
            continue

        if in_block_comment:
            if ch == "*" and nxt == "/":
                in_block_comment = False
                i += 2
            else:
                i += 1
            continue

        if in_string:
            if ch == "\\":
                i += 2
                continue
            if ch == '"':
                in_string = False
            i += 1
            continue

        if ch == "/" and nxt == "/":
            in_line_comment = True
            i += 2
            continue
        if ch == "/" and nxt == "*":
            in_block_comment = True
            i += 2
            continue
        if ch == '"':
            in_string = True
            i += 1
            continue
        if ch == chr(96):
            in_backtick = not in_backtick
            i += 1
            continue

        if ch in "([{":
            stack.append((ch, line))
        elif ch in ")]}":
            if not stack or stack[-1][0] != pairs[ch]:
                raise ValueError(f"unmatched {ch!r} at line {line}")
            stack.pop()
        i += 1

    if in_string:
        raise ValueError("unterminated string literal")
    if in_block_comment:
        raise ValueError("unterminated block comment")
    if in_backtick:
        raise ValueError("unterminated backtick command substitution")
    if stack:
        ch, start_line = stack[-1]
        raise ValueError(f"unclosed {ch!r} from line {start_line}")


def check_metadata(path: Path, text: str) -> None:
    name = path.name.upper()
    if name == "METADATA":
        metadata = Parser().parsestr(text)
        if not metadata.get("Name") or not metadata.get("Version"):
            raise ValueError("distribution METADATA is missing Name or Version")
    elif name == "WHEEL":
        metadata = Parser().parsestr(text)
        if not metadata.get("Wheel-Version") or not metadata.get("Tag"):
            raise ValueError("WHEEL metadata is missing Wheel-Version or Tag")
    elif name == "RECORD":
        rows = list(csv.reader(io.StringIO(text, newline="")))
        if not rows:
            raise ValueError("empty RECORD")
        for row_number, row in enumerate(rows, 1):
            if len(row) != 3 or not row[0]:
                raise ValueError(f"invalid RECORD row {row_number}")
            relative = PurePosixPath(row[0])
            if relative.is_absolute():
                raise ValueError(f"absolute RECORD path on row {row_number}")
            target = (SITE_PACKAGES / Path(*relative.parts)).resolve()
            if target.is_file():
                # Windows Git checkout can normalize text-file line endings,
                # changing RECORD byte counts/hashes without changing content.
                # Check exact sizes and hashes only for binary package assets.
                if target.suffix.lower() in {
                    ".exe", ".dll", ".pyd", ".zip", ".png", ".gif",
                    ".webp", ".ico", ".pem", ".cat",
                }:
                    if row[2] and int(row[2]) != target.stat().st_size:
                        raise ValueError(f"RECORD size mismatch: {row[0]}")
                    if row[1]:
                        algorithm, expected = row[1].split("=", 1)
                        digest = hashlib.new(algorithm, target.read_bytes()).digest()
                        actual = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
                        if actual != expected:
                            raise ValueError(f"RECORD hash mismatch: {row[0]}")
                else:
                    notes["text RECORD entries skipped due to possible line-ending normalization"] += 1
            else:
                notes["missing optional RECORD entries (usually omitted bytecode)"] += 1


def check_pth(path: Path, text: str) -> None:
    for line_number, raw in enumerate(text.splitlines(), 1):
        entry = raw.strip()
        if not entry or entry.startswith("#"):
            continue
        if entry.lower().startswith("import "):
            continue
        target = (path.parent / Path(entry)).resolve()
        if not target.exists():
            raise ValueError(f"path entry on line {line_number} does not exist: {entry}")


def check_certificate_bundle(path: Path, text: str) -> None:
    blocks = re.findall(
        r"-----BEGIN CERTIFICATE-----\s*(.*?)\s*-----END CERTIFICATE-----",
        text,
        flags=re.DOTALL,
    )
    if not blocks:
        raise ValueError("no PEM certificate blocks found")
    for block in blocks:
        pem = "-----BEGIN CERTIFICATE-----\n" + block + "\n-----END CERTIFICATE-----\n"
        ssl.PEM_cert_to_DER_cert(pem)
        notes["PEM certificates"] += 1


def check_pe(path: Path) -> None:
    image = pefile.PE(str(path), fast_load=False)
    image.parse_data_directories()
    if image.FILE_HEADER.NumberOfSections < 1:
        raise ValueError("PE image has no sections")
    if image.OPTIONAL_HEADER.Magic not in (0x10B, 0x20B):
        raise ValueError("unknown PE optional-header magic")
    notes["PE sections"] += image.FILE_HEADER.NumberOfSections
    image.close()


class RepositoryHTMLParser(HTMLParser):
    pass


def check_file(relative: str) -> None:
    path = ROOT / relative
    if not path.is_file():
        raise FileNotFoundError("tracked path is missing from the checkout")

    suffix = path.suffix.lower()
    lower_name = path.name.lower()
    parts = path.parts

    if suffix == ".py":
        with tokenize.open(path) as stream:
            source = stream.read()
        compile(source, relative, "exec")
        counts["Python source syntax (including bundled cpy/)"] += 1
        return

    if lower_name.endswith(".json.gz"):
        with gzip.open(path, "rt", encoding="utf-8-sig") as stream:
            json.load(stream)
        counts["compressed JSON"] += 1
        return

    if suffix == ".json":
        json.loads(read_text(path))
        counts["JSON"] += 1
        return

    if suffix in XML_SUFFIXES:
        ET.parse(path)
        counts["XML / XSD / Wwise work units"] += 1
        return

    if suffix == ".toml" or lower_name == "cargo.lock":
        with path.open("rb") as stream:
            tomllib.load(stream)
        counts["TOML / Cargo lockfiles"] += 1
        return

    if suffix in {".yml", ".yaml"}:
        yaml.compose(read_text(path), Loader=yaml.BaseLoader)
        counts["YAML"] += 1
        return

    if suffix in IMAGE_SUFFIXES:
        with Image.open(path) as image:
            image.verify()
        with Image.open(path) as image:
            frames = 0
            for frame in ImageSequence.Iterator(image):
                frame.load()
                frames += 1
            if frames == 0:
                raise ValueError("image contains no readable frames")
        counts["image files / decoded frames"] += 1
        notes["image frames"] += frames
        return

    if suffix in PE_SUFFIXES:
        check_pe(path)
        counts["Windows PE executables / DLLs / Python extensions"] += 1
        return

    if suffix == ".zip":
        with zipfile.ZipFile(path) as archive:
            corrupt = archive.testzip()
            if corrupt:
                raise ValueError(f"corrupt ZIP member: {corrupt}")
            if not archive.namelist():
                raise ValueError("empty ZIP archive")
        counts["ZIP archives"] += 1
        return

    if suffix == ".gz":
        with gzip.open(path, "rb") as stream:
            while stream.read(1024 * 1024):
                pass
        counts["gzip archives"] += 1
        return

    if suffix == ".pem":
        check_certificate_bundle(path, read_text(path))
        counts["PEM certificate bundles"] += 1
        return

    if suffix == ".html":
        try:
            html_text = read_text(path)
        except UnicodeDecodeError:
            # Bundled pywin32 help files predate UTF-8 and contain Windows-1252
            # punctuation. Decode them with their legacy Windows text encoding.
            html_text = path.read_bytes().decode("cp1252")
        parser = RepositoryHTMLParser(convert_charrefs=True)
        parser.feed(html_text)
        parser.close()
        counts["HTML documents parsed"] += 1
        return

    if suffix == ".mel":
        check_mel(path, read_text(path))
        counts["MEL scripts lexically checked"] += 1
        return

    if suffix == ".js":
        read_text(path)
        counts["JavaScript source files (Node syntax check follows)"] += 1
        return

    if suffix == ".bat":
        content = read_text(path)
        if not content.strip():
            raise ValueError("empty batch launcher")
        references = re.findall(r"%~dp0([^\"%\r\n]+)", content, flags=re.IGNORECASE)
        if not references:
            raise ValueError("launcher has no script-relative executable references")
        for reference in references:
            target = (ROOT / Path(reference.replace("\\", "/"))).resolve()
            if not target.is_file():
                raise ValueError(f"launcher target does not exist: {reference}")
        counts["Windows batch launchers and referenced targets"] += 1
        return

    if any(part.lower().endswith(".dist-info") for part in parts):
        check_metadata(path, read_text(path))
        counts["embedded Python distribution metadata files"] += 1
        return

    if suffix in {".pth", "._pth"}:
        check_pth(path, read_text(path))
        counts["Python path configuration files"] += 1
        return

    if suffix in TEXT_SUFFIXES or lower_name in {
        ".gitignore", "license", "version", "installer", "requested",
        "wheel", "record", "metadata", "top_level.txt",
    }:
        read_text(path)
        counts["other tracked text / configuration files"] += 1
        return

    # Remaining tracked files are opaque vendor/catalog/marker assets. They
    # are still required to exist in the checkout and are counted explicitly.
    path.read_bytes()
    counts["opaque binary / marker assets"] += 1


def main() -> int:
    files = tracked_files()
    if not files:
        print("No tracked files found.", file=sys.stderr)
        return 2

    for relative in files:
        try:
            check_file(relative)
        except Exception as error:
            fail(relative, f"{type(error).__name__}: {error}")

    js_files = [name for name in files if Path(name).suffix.lower() == ".js"]
    for relative in js_files:
        result = subprocess.run(
            ["node", "--check", str(ROOT / relative)],
            cwd=ROOT,
            text=True,
            capture_output=True,
        )
        if result.returncode:
            fail(relative, result.stderr.strip() or "Node syntax check failed")

    print(f"Tracked files in branch checkout: {len(files)}")
    for category, count in sorted(counts.items()):
        print(f"  {category}: {count}")
    for note, count in sorted(notes.items()):
        print(f"  Note — {note}: {count}")

    if failures:
        print(f"\nFAILED: {len(failures)} tracked-file checks:")
        for relative, message in failures:
            print(f"  {relative}: {message}", file=sys.stderr)
        return 1

    accounted_for = sum(counts.values())
    if accounted_for != len(files):
        print(
            f"FAILED: scanner accounted for {accounted_for} of {len(files)} tracked files.",
            file=sys.stderr,
        )
        return 1

    print(f"\nPASS: all {len(files)} tracked files were accounted for and scanned.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
