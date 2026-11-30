"""Assemble the static dashboard into ``_site/``.

The page runs the real ``gstrecon`` package in the browser through Pyodide, so
the build just copies ``web/`` and the package's ``.py`` files side by side and
writes ``py-files.json`` listing what the worker should load.

    python scripts/build_site.py            # build into _site/
    python -m http.server -d _site 8000     # preview at http://localhost:8000
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
PKG = ROOT / "src" / "gstrecon"
OUT = ROOT / "_site"


def build(out: Path = OUT) -> list[str]:
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(WEB, out)
    files: list[str] = []
    for src in sorted(PKG.rglob("*.py")):
        if "__pycache__" in src.parts:
            continue
        rel = src.relative_to(PKG.parent).as_posix()   # gstrecon/...
        dest = out / "py" / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        files.append(rel)
    (out / "py-files.json").write_text(json.dumps(files, indent=1), encoding="utf-8")
    (out / ".nojekyll").write_text("", encoding="utf-8")
    return files


if __name__ == "__main__":
    files = build()
    print(f"Built {OUT} with {len(files)} Python modules")
