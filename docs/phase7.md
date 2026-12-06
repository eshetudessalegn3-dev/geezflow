# Phase 7 — Smart writing: personal dictionary + Script Writer (2026-12-05)

**Status: DONE on Linux, verified headlessly. Nothing in this phase
has run on Windows yet — the same UNVERIFIED note as Phases 1–6.**

Phase 1–6's 1,504 tests (+ 2 skipped) still pass; Phase 7 adds 39 new
tests (1,543 passed + 2 skipped total), and the smoke runner grows
from 106 to 131 checks, all passing.

## 1. The rule that shapes everything

**GeezFlow never changes the user's text without their control.**

* Corrections are NEVER applied silently. The dictionary engine only
  ever *finds* matches and *proposes* them. There are exactly two
  places a correction can change text, and both are explicit and
  reversible:
  1. The editor's autocorrect — **opt-in** (Settings toggle, default
     OFF), only for the user's own correction rules, one word at a
     time at a word boundary, as a single undo step. Ctrl+Z restores
     the original text immediately (and autocorrect does not
     re-apply it after the undo — see §4).
  2. The transcription workspace's "Check against dictionary" — a
     list of suggestions the user accepts or rejects one by one (or
     rejects all). Accepting edits a segment; the pre-correction
     text is kept in the project record and can be restored.
* Abbreviation expansion is never silent either: typing an
  abbreviation shows a suggestion popup (and a status-bar hint);
  the expansion is inserted only when the user accepts with
  Tab/Enter (or clicks it). Typing past it, pressing Escape, or
  clicking elsewhere leaves the abbreviation exactly as typed.
* Word completions are the same: a popup offer, never an insertion.

## 2. Personal dictionary engine

`engine/dictionary/dictionary.py` (+ `database/database.py`:
`dictionary` table, created by `CREATE TABLE IF NOT EXISTS` so
pre-Phase-7 databases gain it on first launch).

**No built-in Amharic wordlist.** The dictionary starts empty and
grows only from the user's own entries — stated in the docs, in the
UI empty state, and in the engine docstring. Nothing is invented.

Entry types: `word` (custom word), `name` (personal name), `term`
(technical term), `expression` (frequently used expression),
`abbreviation` (short form → full expansion in `expansion`),
`correction` (wrong form → correct form in `expansion`). Every entry:
term, type, expansion, note (optional), created date.

Operations: add / edit / delete / search / list by type (all via
`PersonalDictionary`, which reads the database fresh on every call,
so the editor, dictionary page and transcription workspace can never
see stale entries). Empty terms and unknown types are rejected
(`ValueError`).

Import/export (`export_dictionary` / `import_dictionary`): JSON
(default, lossless) and CSV, same four columns
(term/type/expansion/note). Round-trip fidelity is tested both ways.
Import never overwrites and never duplicates: a row whose
term+type already exists is skipped and counted; malformed rows are
reported in the result (`{"imported", "skipped", "errors"}`) and the
rest of the file still imports.

Matching rules (deliberate and simple):

* Prefix suggestions are case-insensitive for Latin (`"Sel"` matches
  `"selam"` and `"Selamawit"`); Ethiopic has no case, so matching
  there is exact. An exact abbreviation match is offered first,
  then prefix matches in alphabetical order.
* Abbreviations match exactly on the whole current word
  (case-insensitive for Latin) — a prefix of an abbreviation is
  never expanded (`"bt"` does not expand `"btw"`).
* Correction matching is whole-word only (`"tehnique"` does not
  match the rule for `"teh"`). A title-case Latin word gets a
  capitalised correction when the stored form is all-lowercase
  (`"Teh"` → `"The"`); an all-caps word keeps the stored form
  (`"TEH"` → `"the"`).

## 3. Dictionary UI page

`ui/dictionary.py` (replaces the placeholder, wired into the
sidebar): searchable list (term / expansion / note), filterable by
type, add/edit dialogs (term, type, expansion, note), delete with a
confirmation dialog, import/export JSON + CSV buttons, and a "Try it
out" test area — type a word and see matching suggestions and the
abbreviation expansion preview, which shows exactly what will be
inserted. Nothing in the test area changes any document.

## 4. Word suggestions + abbreviations in the editor

`ui/editor_page.py` gains a lightweight suggestion popup
(`QListWidget` with `Qt.Popup`, positioned at the cursor) plus a
status-bar hint (`"Tab: expand “btw” → “by the way”"`):

* As the user types, the word before the cursor (≥ 2 letters) is
  looked up in the personal dictionary: prefix completions plus an
  exact abbreviation expansion. The popup appears; Tab/Enter
  accepts the highlighted suggestion (one undo step, so Ctrl+Z
  restores the typed word), Escape dismisses it, Up/Down move in
  it, clicking a row accepts it. Tested with QTest key events.
* The popup check does not require editor focus: offscreen the
  editor never reports focus even while receiving key events, and
  the same code path is what a real desktop uses while typing.
* Autocorrect: Settings toggle `autocorrect` (new default
  `"false"` in `app/configuration.py`, checkbox on the Settings
  page). When ON, a space/newline just typed triggers a check of
  the word just finished against the user's correction rules; a
  match is replaced as one undo step. When OFF (the default),
  nothing changes automatically — verified by test.
* Undo subtlety, found by test: undoing a correction restores the
  original text, which ends in a word boundary, so a naive
  text-changed hook would immediately re-apply the correction and
  Ctrl+Z would appear to do nothing. The editor therefore sets a
  `_suppress_autocorrect_once` flag on Ctrl+Z / Ctrl+Y key presses
  and on the toolbar undo/redo buttons, and skips autocorrect for
  exactly the next text change. (A programmatic `editor.undo()`
  call bypasses the flag — the toolbar and keyboard paths, which
  is what a user uses, both set it.)

## 5. Transcription correction suggestions

`ui/transcription.py` gains a "Check against dictionary" section
(button + suggestions list + Accept selected / Reject selected /
Accept all / Reject all / Restore original ASR text):

* The check scans the merged segments with
  `find_correction_suggestions` and lists each match as
  `“wrong” → “correct”  [mm:ss]  context`. Checking alone changes
  nothing.
* Accepting one suggestion edits that segment's text in place
  (owning chunk + transcript saved). Accept-all applies
  latest-first per segment so earlier word offsets stay valid.
  Rejecting (one or all) leaves the transcript untouched;
  rejected suggestions stay rejected until the next check.
* The original ASR text is preserved: the first check for a project
  stores the current segment texts as a JSON list in the new
  `pre_correction_transcript` column on `transcriptions` (added by
  migration, so pre-Phase-7 databases gain it). "Restore original
  ASR text" writes those texts back into the segments (and the
  database) — tested accept / reject / restore-all.

## 6. Script Writer workspace

`ui/script_writer.py` (replaces the placeholder, wired into the
sidebar + the dashboard card, which already pointed at
`script_writer`). It **reuses** the Quick Typing editor component
— the page embeds a real `EditorPage` (workspace `"script"`) and
adds only script-specific chrome around it, so there is no second
editor to drift: same undo history, find/replace bar, autosave,
keyboard, TXT/DOCX export and focus mode. `EditorPage` gained a
`workspace` parameter so its saves land in the right workspace.

Script-specific additions, all real and tested:

* Word-count goal with a live progress indicator: user sets a
  target (spinbox, 10–10,000 words, default 500, stored in
  settings as `script_goal_words`); the progress bar and label
  (`"6 / 10 words (60%)"`) update live from the editor's
  `counts_changed` signal.
* Paragraph management: move the paragraph at the cursor up/down
  (swaps paragraph text, keeps blank-line separators, one undo
  step, returns False at the ends) and split paragraph at the
  cursor (inserts a blank line, one undo step). Paragraph =
  the editor's own definition (blocks separated by blank lines).
* Autosave + document recovery: a script is a document in the
  `documents` table with workspace `"script"` (the embedded
  editor's debounced autosave writes it); the Scripts list shows
  saved scripts and reopens them. `Database.list_documents` gained
  an optional `workspace` filter for this.
* Search/replace, TXT/DOCX export, focus mode and the on-screen
  keyboard toggle: the embedded editor's own features, surfaced
  with buttons (Find/Replace opens its find bar; Focus toggles
  its focus mode, which hides the sidebar via the main window).
* Voice-typing insert: the 🎤 button opens Voice Typing and the
  main window routes that one result back into the script
  (`_voice_insert_target`, used once, then reset — the next voice
  insert goes back to Quick Typing as before).

Honest scope: no AI script generation, no paid services, no
built-in script templates.

## 7. Tests

* `pytest tests/` — **1,543 passed + 2 skipped** (1,504 pre-existing
  + 39 new in `tests/test_dictionary_phase7.py`). New coverage:
  * Engine: starts empty, CRUD + validation, search/filter by
    type, prefix suggestions + case handling, abbreviation
    exact-match-only, correction matching + capitalisation,
    whole-word-only scanning, JSON + CSV round-trip, import
    dedup/skip/bad-row handling.
  * Editor: suggestion popup + Tab accept, abbreviation preview
    shows exactly what will be inserted and inserts nothing before
    accept, Escape dismisses, accept is one undo step, no
    suggestions with an empty dictionary, autocorrect default OFF
    (setting + behaviour), autocorrect ON corrects at the boundary
    and Ctrl+Z restores the original, autocorrect applies only the
    user's own rules, Settings toggle persists.
  * Dictionary page: list/filter/search, test area, empty state,
    delete needs confirmation (cancel keeps, confirm removes),
    import/export round-trip through the page.
  * Transcription: check lists suggestions and preserves the
    pre-correction text in the project record, accept/reject/
    restore, reject-all changes nothing, accept-all, check with
    no rules, restore without a check fails.
  * Script Writer: real page, goal progress, paragraph move
    up/down (incl. ends), split (incl. undo), save + recovery as
    a `script`-workspace document, autosave creates a script
    document, TXT/DOCX export, voice-insert routing (one-shot
    target, then back to Quick Typing), find bar + focus mode.
* `python tests/smoke_run.py` — **131/131** (was 106; +25 Phase 7
  checks: placeholders gone, dictionary empty state / list /
  test area / JSON round-trip / exact abbreviation match,
  autocorrect default off, popup offer + explicit Tab accept +
  no silent insert, autocorrect off/on/undo, script writer goal
  / move / split / save-as-script / recovery / export,
  transcription check + accept + restore).
* All headless (`QT_QPA_PLATFORM=offscreen`). No Windows run yet.

## 8. Dependencies

None added. `requirements.txt` unchanged (still PySide6-Essentials
6.12.1, pytest 9.2.0, python-docx 1.1.0, faster-whisper 1.2.1,
sounddevice 0.5.2, numpy 2.3.4, av 18.1.1 — all pinned, minimal).

## 9. Files

Created:

* `engine/dictionary/dictionary.py` — `PersonalDictionary`,
  `find_correction_suggestions`, import/export.
* `engine/dictionary/__init__.py` — package exports.
* `ui/dictionary.py` — Dictionary workspace.
* `ui/script_writer.py` — Script Writer workspace (embeds
  `EditorPage`).
* `tests/test_dictionary_phase7.py` — 39 tests.
* `docs/phase7.md` — this file.

Modified:

* `database/database.py` — `dictionary` table + CRUD/search
  methods, `pre_correction_transcript` column on `transcriptions`
  (migration), `list_documents(workspace=...)` filter,
  `set_pre_correction_transcript`.
* `ui/editor_page.py` — suggestion popup + hint, explicit
  Tab/Enter accept, opt-in autocorrect with undo suppression,
  `workspace` parameter, public `toggle_find_bar()`.
* `ui/transcription.py` — "Check against dictionary" section
  (suggest / accept / reject / accept-all / reject-all / restore).
* `ui/settings_page.py` — autocorrect checkbox (opt-in, off).
* `ui/main_window.py` — Dictionary + Script Writer pages wired
  in; voice-insert routing for the Script Writer (one-shot target).
* `ui/placeholder.py` — both Phase 7 placeholders removed; the
  table is now empty (kept for future phases).
* `app/configuration.py` — default `autocorrect="false"`.
* `ui/i18n.py` — `settings_autocorrect` (EN + AM, first-pass AM).
* `tests/smoke_run.py` — 25 new Phase 7 checks (106 → 131).
* `docs/build-progress.md`, `README.md` — Phase 7 entries.

Not changed: `requirements.txt` (no new dependencies),
`engine/keyboard/`, `engine/windows/`, `engine/voice/`,
`engine/transcription/` (no engine or pipeline change — the
transcription page only reads segments and edits their text),
`keyboard_layouts/`.

## 10. Known limitations

* **Not run on Windows yet** (same as Phases 1–6).
* The suggestion popup is a plain list: no fuzzy matching, no
  ranking beyond "exact abbreviation first, then alphabetical",
  no learning from accepted suggestions.
* Autocorrect only fires at a space/newline boundary, only for
  whole words, and only for the user's own correction rules —
  it cannot fix a word mid-sentence or a phrase, and it does not
  run on pasted text that does not end in a boundary (pasted text
  ending in a space *does* get its last word checked).
* Dictionary suggestions are prefix-only and read the whole
  dictionary on every keystroke (a `LIMIT 1000` read + an
  in-memory scan). Fine for a personal dictionary; it would need
  an index if a user ever added thousands of entries.
* Transcription suggestions are word-level, not phrase-level:
  a correction rule whose wrong form is a multi-word phrase will
  never match, because the scanner matches single words.
* The pre-correction text is captured on the *first* dictionary
  check for a project — manual segment edits made before that
  first check are part of the "original" that restore brings back.
* The Script Writer goal is one target for the workspace (stored
  in settings), not a per-script goal.
* A programmatic `editor.undo()` call bypasses the
  autocorrect-undo suppression flag (the keyboard and toolbar
  paths set it); only the user-facing paths are covered.
* Amharic UI labels remain a first-pass by a non-native speaker
  (Phase 1 note); the new pages' bodies are English for now.

## 11. What Phase 8 must do (from the plan)

Performance and quality pass (per the roadmap in the README).
Phase 7 leaves no open feature work of its own behind except the
limitations in §10.
