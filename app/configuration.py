"""GeezFlow configuration: paths and default settings.

User data lives under the OS app-data location via QStandardPaths, so on
Windows it is %APPDATA%\\GeezFlow and on Linux ~/.local/share/GeezFlow.
Nothing is ever written next to the program files.
"""

import os
from pathlib import Path

from PySide6.QtCore import QStandardPaths

from app._version import __version__ as APP_VERSION
from app.paths import resource_path  # noqa: F401  (re-exported)

APP_NAME = "GeezFlow"
ORG_NAME = "GeezFlow"

DEFAULT_SETTINGS = {
    # Appearance
    "theme": "dark",              # "dark" | "light"
    "language": "en",             # "en" | "am"  (default UI language)
    "interface_font_size": "13",  # application font size in points
    # Behaviour
    "autosave": "true",           # "true" | "false"
    "autosave_interval": "30",    # seconds of quiet before an autosave fires
    "notifications": "true",      # "true" | "false" (in-app status messages)
    "autocorrect": "false",       # Phase 7: autocorrect from the user's own
    # dictionary correction rules only; opt-in, default OFF. When off
    # (the default) nothing is ever changed automatically.
    "default_workspace": "home",  # page id opened at startup
    # Keyboard
    "keyboard_layout": "amharic_phonetic",  # "amharic_phonetic" | "english"
    "keyboard_visible": "true",   # show the on-screen keyboard by default
    "keyboard_size": "medium",    # "small" | "medium" | "large"
    # Windows integration (Phase 4)
    "tray_enabled": "true",       # hide to the system tray on close
    "startup_enabled": "false",   # start GeezFlow with Windows (Run key)
    "language_switch_hotkey": "Ctrl+Alt+A",  # global hotkey (Windows)
    # Voice / AI (Phase 5)
    "voice_model": "",            # model id, empty = none installed
    "voice_language": "am",
    # Performance (Phase 8): low-memory mode, default OFF. See
    # app/configuration.py helpers below and docs/phase8.md for
    # exactly what it changes.
    "low_memory_mode": "false",  # "true" | "false"
}

# Phase 8 — Low-memory mode constants. These are the mode's
# concrete, testable behaviours (see docs/phase8.md §3):
#
# * ASR model unloaded after every transcription run (never kept
#   resident for reuse — see engine/transcription/pipeline.py
#   ``keep_loaded``).
# * Transcription playback cache capped at 10 minutes of audio
#   (see engine/transcription/audio_import.py ``max_seconds``).
# * Autosave interval floored at 60 s (fewer disk writes).
# * Editor live-count debounce raised to 500 ms (from 150 ms).
# * Any cached ASR engine is evicted the moment the mode is
#   turned on (see ui/transcription.py ``refresh()``).
LOW_MEMORY_AUTOSAVE_FLOOR_SECONDS = 60
LOW_MEMORY_COUNT_DEBOUNCE_MS = 500
NORMAL_COUNT_DEBOUNCE_MS = 150
LOW_MEMORY_PLAYBACK_CACHE_MAX_SECONDS = 600.0


def is_low_memory(db) -> bool:
    """True when Low-memory mode is on (default off)."""
    return db.get_setting("low_memory_mode", "false") == "true"


def effective_autosave_interval_seconds(db) -> int:
    """Autosave interval actually used: the user's setting, floored
    at 60 s in Low-memory mode (fewer disk writes)."""
    try:
        interval = int(db.get_setting("autosave_interval", "30"))
    except ValueError:
        interval = 30
    if is_low_memory(db):
        interval = max(interval, LOW_MEMORY_AUTOSAVE_FLOOR_SECONDS)
    return max(1, interval)


def count_debounce_ms(db) -> int:
    """Editor live-count debounce: 150 ms normally, 500 ms in
    Low-memory mode (fewer full-text recounts while typing)."""
    return (LOW_MEMORY_COUNT_DEBOUNCE_MS if is_low_memory(db)
            else NORMAL_COUNT_DEBOUNCE_MS)


def playback_cache_max_seconds(db) -> float | None:
    """Playback-cache cap: 600 s of audio in Low-memory mode,
    no cap (None) otherwise."""
    return (LOW_MEMORY_PLAYBACK_CACHE_MAX_SECONDS if is_low_memory(db)
            else None)

PAGE_IDS = [
    "home",
    "quick_typing",
    "voice_typing",
    "transcription",
    "script_writer",
    "documents",
    "dictionary",
    "keyboard",
    "ai_models",
    "history",
    "settings",
]


def data_dir() -> Path:
    """Per-user data directory (created on demand)."""
    base = QStandardPaths.writableLocation(QStandardPaths.AppDataLocation)
    if not base:
        # No QApplication yet (e.g. very early import): fall back to the
        # platform default by hand.
        if os.name == "nt":
            base = str(Path(os.environ.get("APPDATA", "~")) / ORG_NAME / APP_NAME)
        else:
            base = str(Path.home() / ".local" / "share" / APP_NAME)
    path = Path(base)
    path.mkdir(parents=True, exist_ok=True)
    return path


def db_path() -> Path:
    return data_dir() / "geezflow.db"


def models_dir() -> Path:
    path = data_dir() / "models"
    path.mkdir(parents=True, exist_ok=True)
    return path
