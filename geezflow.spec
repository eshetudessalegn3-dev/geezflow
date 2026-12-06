# -*- mode: python ; coding: utf-8 -*-
"""GeezFlow PyInstaller spec (Phase 9).

Build with:  pyinstaller geezflow.spec --noconfirm --clean
(from the project root; the Windows build does this in CI —
see .github/workflows/build-windows.yml).

Produces a one-folder bundle: dist/GeezFlow/GeezFlow.exe (+ the
bundled libraries and data files). The Inno Setup script
(installer/geezflow.iss) packages exactly that folder.

Rules honoured here:

* Entry point is app/main.py; the app is windowed (console=False)
  — the user never sees a console window.
* Version comes from the single source of truth, app/_version.py
  (read below, never hard-coded here).
* Data files are the ones the app needs at runtime: the Amharic
  keyboard layouts (phonetic.json AND the generated Keyman
  geezflow.kmn), the UI themes, the model registry, LICENSE and
  README.md. At runtime they are resolved through
  ``app.paths.resource_path()`` (``sys._MEIPASS`` when frozen,
  project root in development) — the spec places them at the
  bundle root in exactly the layout that function expects.
* Hidden imports are listed explicitly — PyInstaller's
  auto-detection alone misses the lazy imports (faster-whisper,
  av, sounddevice, docx are all imported lazily on first use,
  see docs/phase8.md) and the CTranslate2/onnxruntime backends.
* NEVER bundled: tests/, docs/, .venv, __pycache__ (nothing
  imports them, so PyInstaller never collects them — the
  excludes list below states it explicitly), and NO speech
  model: models are downloaded by the user in-app into the
  user-data folder (see docs/phase5.md) and are never in the
  installer. Only models/model_registry.json (the catalogue)
  is bundled.
* PyInstaller is a BUILD tool, not a runtime dependency: it is
  NOT in requirements.txt. CI installs it separately (pinned).
"""

import re
from pathlib import Path

ROOT = Path(SPECPATH)


def _read_version() -> str:
    """Read the version from the single source of truth."""
    text = (ROOT / "app" / "_version.py").read_text(encoding="utf-8")
    match = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    assert match, "app/_version.py must define __version__"
    return match.group(1)


VERSION = _read_version()

a = Analysis(
    [str(ROOT / "app" / "main.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[
        # Amharic keyboard layouts: phonetic.json (the engine's
        # mapping) + geezflow.kmn (the generated Keyman keyboard).
        ("keyboard_layouts/amharic", "keyboard_layouts/amharic"),
        # UI themes (dark/light .qss) loaded at startup.
        ("ui/themes", "ui/themes"),
        # Model catalogue (verified licenses/sizes). The models
        # themselves are NEVER bundled — see the header comment.
        ("models/model_registry.json", "models"),
        ("LICENSE", "."),
        ("README.md", "."),
    ],
    hiddenimports=[
        # Qt (PySide6-Essentials).
        "PySide6",
        "PySide6.QtCore",
        "PySide6.QtGui",
        "PySide6.QtWidgets",
        # ASR backend (lazy import in engine/voice/asr.py).
        "faster_whisper",
        "ctranslate2",
        # VAD filtering inside faster-whisper.
        "onnxruntime",
        "tokenizers",
        "huggingface_hub",
        # Audio decoding (lazy import in engine/transcription/).
        "av",
        # Microphone input (lazy import in engine/voice/).
        "sounddevice",
        # Audio buffers / resampling (lazy import, Phase 8).
        "numpy",
        # DOCX export (lazy import in the editor).
        "docx",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # Dev-only: never collected (nothing imports them), listed
        # here so the exclusion is explicit, not accidental.
        "tests",
        "pytest",
        "tkinter",
    ],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="GeezFlow",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,  # windowed: no console window for the user
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    version=None,  # Windows version resource: set by CI if needed
    icon=None,  # no .ico in the repo yet; the exe uses the default icon
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="GeezFlow",
)
