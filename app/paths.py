"""Shipped-data paths (Phase 9).

Stdlib only, on purpose: the keyboard engine
(``engine/keyboard/engine.py``) is documented as UI-independent
(pure Python, no Qt imports) and it needs this function, so this
module must never import PySide6 or anything heavy.
"""

import sys
from pathlib import Path


def resource_path(*parts: str) -> Path:
    """Path to a file shipped with the app (layouts, themes, registry).

    In development: relative to the project root. In a PyInstaller
    bundle (``sys.frozen``): relative to ``sys._MEIPASS``, the
    bundle directory (one-dir) or extraction dir (one-file) — the
    spec places the data files there. This is the ONLY place that
    knows about frozen layouts; every data-file lookup goes
    through it, so the installed app can never silently read from
    the wrong place (or silently fall back: themes fail empty and
    the keyboard engine has a built-in fallback, so a wrong path
    would otherwise be invisible — see docs/phase9.md §2).
    """
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS).joinpath(*parts)
    return Path(__file__).resolve().parents[1].joinpath(*parts)
