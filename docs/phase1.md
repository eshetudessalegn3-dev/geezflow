# GeezFlow — Phase 1 (Foundation) notes

Date: 2026-12-05. Built and tested on Linux (this machine); **no Windows
run has happened yet** — the user tests on his own Windows laptop next.

## What was built

- PySide6 desktop app: sidebar (11 items), top bar, status bar, stacked
  pages; every sidebar item navigates to a real page.
- Home dashboard with 6 feature cards that navigate; recents, model
  status, activity and quick settings read the real local database, with
  honest empty states (no invented documents/activity).
- Settings page (theme, language, autosave, default workspace) backed by
  SQLite; changes apply immediately and persist across restarts.
- History page showing the real activity log.
- Dark and light QSS themes; theme toggle works immediately and persists.
- Language selector (English / አማርኛ) for the UI chrome (sidebar, top
  bar, dashboard headings, status bar). Page bodies are translated as
  they are built in later phases.
- Placeholder pages for Phase 2–7 workspaces, each naming the phase that
  builds it.
- 13 pytest tests + a standalone smoke runner (`tests/smoke_run.py`),
  all headless (offscreen). 13/13 pass; smoke 26/26 checks pass.

## Key technical decisions

1. **PySide6-Essentials only, not the full PySide6 metapackage.**
   The app uses QtWidgets/QtCore/QtGui/QtTest only. The full package
   pulls in WebEngine/Pdf/Addons (hundreds of MB) for nothing. Verified
   the app and full test suite pass against an Essentials-only venv.
2. **User data under QStandardPaths.AppDataLocation.** On Windows this
   is `%APPDATA%\GeezFlow\GeezFlow\geezflow.db`; on Linux
   `~/.local/share/GeezFlow/GeezFlow/geezflow.db`. Nothing is written
   next to the program files.
3. **SQLite settings table, not QSettings.** One store for settings,
   documents, transcriptions and activity; easy to back up, inspect and
   move. Settings are seeded from `DEFAULT_SETTINGS` on first run.
4. **No AI model is loaded at startup.** The model manager and ASR
   engine arrive in Phase 5; until then the status bar honestly says
   "No model installed".
5. **No fake features.** Unbuilt workspaces are labelled placeholders
   with their phase number. The dashboard never invents documents.
6. **Amharic UI labels are a first pass** by a non-native speaker and
   must be reviewed by a native speaker before the first public release
   (see `ui/i18n.py`).

## Environment notes (this Linux build machine)

- Python 3.12.3, git 2.43.0, 128 GB disk free.
- PySide6 needs the system EGL library: `sudo apt install libegl1`
  was required before Qt would import (`libEGL.so.1` missing). On
  Windows this is a non-issue (Qt ships its own ANGLE/D3D backend).
- Tests run with `QT_QPA_PLATFORM=offscreen`; no display server needed.

## Known limitations (Phase 1)

- **Not run on Windows yet.** Code is cross-platform PySide6 with no
  Windows-only calls, but the first real Windows launch is still
  untested — that is the user's next step.
- No editor, no keyboard engine, no voice, no transcription yet
  (Phases 2–6).
- Word/character counts in the status bar show "—" until an editor
  exists (Phase 2).
- The settings gear button in the top bar uses a "⚙" text glyph; a
  proper icon set arrives with the resources pass (Phase 2).
- No system tray yet (Phase 4) and no installer yet (Phase 9).

## Next: Phase 2 (Interactive UI)

Dashboard polish, Quick Typing editor workspace, Settings completion,
document manager (real CRUD on the `documents` table), on-screen
keyboard shell with clickable keys.
