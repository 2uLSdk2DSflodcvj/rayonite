"""List translatable strings (arguments of _() and plural()) and report missing French entries.

Usage: python scripts/extract_strings.py [--missing]
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Strings translated through variables (dict values passed to _()).
EXTRA = [
    "Original", "Vivid", "Warm", "Cool", "Mono", "Noir", "Fade", "Sepia",
    "Exposure", "Contrast", "Saturation", "Warmth", "Sharpness", "Vignette",
    "Arrow", "Pen", "Highlighter", "Line", "Rectangle", "Ellipse", "Text", "Number", "Pixelate", "Blur", "Black box",
    "Description", "Author", "Copyright", "Title", "Artist", "Album", "Year", "Genre", "Comment", "Subject", "Keywords",
    "Tangerine", "Grapefruit", "Lime", "Blueberry", "Grape", "Midnight",
]


def strings() -> list[str]:
    found: list[str] = []
    for path in sorted((ROOT / "rayonite").rglob("*.py")):
        if "locales" in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = node.func.id if isinstance(node.func, ast.Name) else None
            args = []
            if name == "_" and node.args:
                args = [node.args[0]]
            elif name == "plural" and len(node.args) >= 3:
                args = node.args[1:3]
            for arg in args:
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and arg.value not in found:
                    found.append(arg.value)
    for extra in EXTRA:
        if extra not in found:
            found.append(extra)
    return found


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    all_items = strings()
    items = all_items
    if "--missing" in sys.argv:
        from rayonite.locales.fr import STRINGS

        items = [s for s in all_items if s not in STRINGS]
        unused = [k for k in STRINGS if k not in all_items and not k.startswith("suffix:")]
        if unused:
            print("# unused:", unused, file=sys.stderr)
    for s in items:
        print(repr(s))
    print(f"# {len(items)} strings", file=sys.stderr)
