from __future__ import annotations

import json
import os
import sys
import traceback
from pathlib import Path


def main() -> int:
    if len(sys.argv) != 3:
        raise SystemExit("Usage: diagnose_python314_font.py ROOT OUTPUT.json")

    root = Path(sys.argv[1]).resolve()
    output = Path(sys.argv[2]).resolve()
    os.chdir(root)
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("PYTHONUTF8", "1")

    # The CI screenshots show tofu glyphs on both interpreters. Query only the
    # system font catalogue here; do not construct raw fonts or start the
    # application, which would mix the diagnosis with the startup benchmark.
    from PySide6.QtWidgets import QApplication
    from PySide6.QtGui import QFontDatabase

    app = QApplication([])
    families = QFontDatabase.families()
    lower = {family.casefold(): family for family in families}
    common = (
        "Consolas",
        "Segoe UI",
        "Arial",
        "Tahoma",
        "Verdana",
        "Microsoft Sans Serif",
        "DejaVu Sans",
        "Liberation Sans",
    )
    result = {
        "font_family_count": len(families),
        "consolas_available": "consolas" in lower,
        "common_font_families": {
            family: lower.get(family.casefold()) for family in common
        },
        "family_sample": sorted(families)[:80],
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
    app.quit()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except BaseException:
        traceback.print_exc()
        raise
