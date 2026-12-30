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

    from LtMAO import setting
    setting.init()
    import LtMAO.qtGUI as qtGUI
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QFontDatabase, QFontInfo, QRawFont

    result: dict[str, object] = {}

    def inspect_font() -> None:
        app = qtGUI.qtwidgets.app
        font = app.font()
        info = QFontInfo(font)
        raw = QRawFont.fromFont(font)
        families = QFontDatabase.families()
        result.update({
            "requested_family": font.family(),
            "resolved_family": info.family(),
            "style_name": info.styleName(),
            "exact_match": info.exactMatch(),
            "consolas_in_font_database": any(
                family.casefold() == "consolas" for family in families
            ),
            "raw_font_valid": raw.isValid(),
            "raw_font_family": raw.familyName(),
            "glyph_support": {
                character: raw.supportsCharacter(ord(character))
                for character in "AaZz09"
            },
        })
        QTimer.singleShot(0, app.quit)

    qtGUI.show(on_shown=inspect_font)

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
