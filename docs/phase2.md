# GeezFlow — Phase 2 (Interactive UI) notes

Date: 2026-12-05. Built and tested on Linux (this machine), headless
(`QT_QPA_PLATFORM=offscreen`); **no Windows run has happened yet**.

Phase 1's 13 tests still pass; Phase 2 adds 33 more (46 total) and the
smoke runner grows from 26 to 49 checks, all passing.

## What was implemented

### 1. Dashboard polish (`ui/dashboard.py`)
- The 6 feature cards and all sections are unchanged in behaviour.
- Recent documents are now clickable: clicking one opens it in the
  Quick Typing editor (document id stored on the list item).
- Spacing/empty states tidied (lists hide when empty, empty labels show).

### 2. Quick Typing editor (`ui/editor_page.py`)
- Real editor on `QPlainTextEdit`: English and Amharic (Ethiopic
  Unicode) typing, built-in undo/redo (buttons + Ctrl+Z/Ctrl+Y).
- Find and replace bar (Ctrl+F / Find button): find next/previous with
  wrap-around, replace one, replace all (with a count).
- Live word / character / paragraph counts in the page status line and
  mirrored into the main-window status bar (the Phase 1 "—"
  placeholders are gone). Paragraph = block separated by blank line(s).
- Autosave: debounced single-shot timer using the `autosave_interval`
  setting (default 30 s of quiet); creates the document on first
  autosave, so an autosaved draft is recoverable from the document
  manager. Status shows "Autosaved HH:MM" / "Unsaved changes" / "Saved
  HH:MM". `autosave_now()` flushes immediately (used by tests).
- Adjustable font size (10–28 pt) and line spacing (1.0 / 1.15 / 1.5 /
  2.0, applied via block formats only when changed).
- Focus mode hides the sidebar (main window `set_focus_mode`); the
  button toggles back.
- Export to TXT (plain UTF-8) and DOCX (`python-docx`, one paragraph
  per line) via save dialogs; `export_txt(path)` / `export_docx(path)`
  are directly testable.
- Unsaved changes are never silently discarded: New/Open asks first
  (via a `confirm_handler` seam, real `QMessageBox` by default).

### 3. Settings completion (`ui/settings_page.py`)
New sections, all persisted in SQLite and applied immediately:
- Default language (the existing language selector, relabelled),
  default workspace (existing).
- Autosave on/off (existing) + autosave interval (5–300 s).
- Notifications on/off (controls in-app status messages).
- Interface font size (10–18 pt, applied via `QApplication.setFont`).
- Keyboard layout selector (English / Amharic phonetic) — applied to
  the on-screen keyboard and the status bar.
- On-screen keyboard visibility default and keyboard size
  (small / medium / large).
- The base QSS rule in both themes no longer sets `font-size: 13px`
  (removed deliberately so the font-size setting can take effect;
  nav buttons keep their own size).

New defaults in `app/configuration.py`: `autosave_interval="30"`,
`notifications="true"`, `interface_font_size="13"`,
`keyboard_visible="true"`, `keyboard_size="medium"`.

### 4. Document manager (`ui/documents_page.py`)
- Full CRUD on the existing `documents` table: new, open, save-as (in
  the editor), rename, delete with a confirmation dialog.
- Search by title/content (`Database.search_documents`, LIKE query);
  empty query lists everything, no match shows an honest empty state.
- Recent-documents list; double-click (or Open) loads the document
  into the editor. `delete_document(doc_id, confirm=True)` returns
  False when the user cancels or the document is missing.
- Database additions (`database/database.py`): `update_document`,
  `rename_document`, `search_documents`.

### 5. On-screen keyboard (`ui/keyboard_widget.py`, `engine/keyboard/engine.py`)
- `KeyboardEngine` (`engine/keyboard/engine.py`): clean interface —
  `press_key(key)`, `backspace() -> bool`, `commit() -> str`,
  `set_layout(layout)`, `shift_active` / `caps_active`,
  `display_label(key)`. See the module docstring for the contract.
- **Phase 2 behaviour is DIRECT INSERTION**: the character on the key
  goes into the active editor exactly as pressed. No composition,
  no longest-match parsing, no pending-input buffer. Shift is
  one-shot, Caps Lock latches, digits/punctuation shift normally.
- `OnScreenKeyboard`: realistic QWERTY rows (numbers, QWERTY, ASDF,
  ZXCV, bottom row) with every key clickable — letters, numbers,
  punctuation, Shift (x2), Caps Lock, Backspace, Enter, Space, Tab,
  Escape, arrow keys. Buttons use `NoFocus` so the editor keeps focus.
  Every click goes through the engine; the widget emits
  `insert_text` / `delete_requested` / `cursor_move_requested` /
  `escape_pressed`, which the editor connects to real edits.
- Docked below the editor (toggleable, default from settings) and
  floating (`FloatingKeyboardWindow`): separate resizable window,
  draggable, always-on-top toggle, minimize/close; closing hides it
  and the editor reopens the same window.
- Keyboard size adjustable (small/medium/large key heights).
- Layout selector changes key labels. Amharic phonetic labels in
  Phase 2 are the base (first-form) Ethiopic syllables for the
  standard phonetic correspondences (h->ሀ, l->ለ, m->መ, …); pressing
  one inserts that single syllable directly. Full phonetic typing
  ("ha" -> ሃ) is Phase 3 composition work — see below.

### 6. Status bar wiring (`ui/main_window.py`)
- Word/character/paragraph counts come live from the editor
  (`counts_changed` signal); the autosave label also shows the
  editor's current save state. Sidebar reference kept so focus mode
  can hide it. Editor/document/settings pages are added in
  `PAGE_IDS` order (navigation indexes by it).

## Decisions
- `QPlainTextEdit`, not `QTextEdit`: plain-text editing is faster for
  long documents and matches the Phase 2 scope (no rich text yet).
- Counts are debounced (150 ms), never recomputed per keystroke; line
  spacing is reformatted only when the user changes it — this is what
  keeps long documents responsive. No per-keystroke full-document
  rescans exist anywhere in the editor.
- Autosave uses a single-shot `QTimer` on the GUI thread (a short DB
  write); no background thread, no blocking work on the GUI thread.
- The engine is UI-independent (pure Python, no Qt): it is unit-tested
  without a window, and the keyboard widget is the only caller.
- `python-docx==1.1.0` added for DOCX export only; nothing else added.

## Dependencies
- `python-docx==1.1.0` (new; pulls in `lxml` and `typing-extensions`
  transitively). `requirements.txt` stays pinned and minimal.

## Tests
- `pytest tests/` — 46 passed (13 Phase 1 + 33 new).
  New: `tests/test_editor.py` (typing/counts, undo/redo, find/replace,
  autosave round-trip + recovery, export, focus mode),
  `tests/test_documents.py` (CRUD, search, delete-confirmation,
  dashboard recents), `tests/test_keyboard.py` (engine direct
  insertion, Shift/Caps/Backspace/Space/Enter, clicks insert real
  text, floating window), `tests/test_settings_phase2.py` (new
  settings persist and apply).
- `python tests/smoke_run.py` — 49/49 checks pass (was 26).
- All headless (`QT_QPA_PLATFORM=offscreen`). Full suite takes ~2 min
  on this 1.5-CPU VM (window-fixture setup dominates); individual
  tests run in <1 s.

## Known limitations
- **Not run on Windows yet** (same as Phase 1).
- Amharic phonetic typing is direct insertion only: one key = one
  base syllable. No vowel composition, no longest-match, no
  dead-key/pending-input behaviour — that is Phase 3.
- The nav "Keyboard" page is still a Phase 3 placeholder; the
  on-screen keyboard itself lives in the editor (docked/floating).
- DOCX export is plain paragraphs (no bold/italic/fonts yet — the
  editor is plain text).
- Find/replace is plain text (no regex, no case-sensitive toggle yet).
- Notifications setting currently only gates in-app status messages;
  there is no system notification centre yet.
- Line spacing applies to all blocks at once (no per-paragraph
  spacing yet).

## What Phase 3 must do (keyboard engine)
- Replace `KeyboardEngine` internals with real phonetic composition:
  longest-match parsing, pending-input buffer, layout JSON files
  under `keyboard_layouts/` (the README there already reserves them).
- Keep the public interface unchanged: `press_key(key)`,
  `backspace()`, `commit()`, `set_layout(layout)` — the on-screen
  keyboard call sites must not change.
- Composition changes what `commit()` returns (a composed syllable
  instead of the raw key) and what `backspace()` means (undo a
  pending composition step before deleting editor text); the engine
  must expose that so the UI can show pending input.
- Build the Keyboard nav page (layouts, system-wide typing settings
  are Phase 4) and replace the Phase 2 base-syllable labels with the
  real layout data.
