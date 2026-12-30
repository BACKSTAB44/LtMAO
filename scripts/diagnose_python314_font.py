from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def main() -> int:
    if len(sys.argv) != 3:
        raise SystemExit("Usage: diagnose_python314_font.py ROOT OUTPUT.json")

    root = Path(sys.argv[1]).resolve()
    output = Path(sys.argv[2]).resolve()
    os.chdir(root)
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("PYTHONUTF8", "1")

    # Isolate font discovery from the rest of LtMAO's startup path. This uses
    # the same PySide6 runtime and the exact application font request, while
    # avoiding window/page imports that are irrelevant to font resolution.
    from PySide6.QtWidgets import QApplication
    from PySide6.QtGui import QFont, QFontDatabase, QFontInfo, QRawFont

    app = QApplication([])
    requested = QFont("Consolas", weight=14)
    app.setFont(requested)
    font = app.font()
    info = QFontInfo(font)
    raw = QRawFont.fromFont(font)
    families = QFontDatabase.families()

    result = {
        "requested_family": requested.family(),
        "resolved_family": info.family(),
        "style_name": info.styleName(),
        "exact_match": info.exactMatch(),
        "consolas_in_font_database": any(
            family.casefold() == "consolas" for family in families
        ),
        "raw_font_valid": raw.isValid(),
        "raw_font_family": raw.familyName(),
        "glyph_support": {
            character: raw.supportsCharacter(character)
            for character in "AaZz09"
        },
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
        import traceback
        traceback.print_exc()
        raise
