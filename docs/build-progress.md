# GeezFlow — Build Progress Log

Coordinator log. One entry per phase. All work on Linux (this machine);
no Windows run yet. The finished app must install with a double-click
setup.exe (Phase 9) — no venv/pip/Command Prompt steps for the user.

## Phase 1 — Foundation (2026-12-05) — DONE, verified
- PySide6 app shell: sidebar (11 items), top bar, status bar, dashboard,
  Settings (SQLite), dark/light themes, EN/AM chrome, placeholders.
- Deps: PySide6-Essentials 6.12.1, pytest 9.2.0.
- Tests: 13/13 pytest, smoke 26/26. Verified by coordinator re-run.
- Notes: libegl1 needed on this Linux machine (not persistent across VM
  restarts — reinstall with `sudo apt install libegl1` if Qt fails to import).
- Doc: docs/phase1.md

## Phase 2 — Interactive UI (2026-12-05) — DONE, verified
- Real Quick Typing editor (QPlainTextEdit): typing, undo/redo,
  find/replace, live word/char/paragraph counts in the status bar,
  debounced autosave with "Autosaved HH:MM", font size, line spacing,
  focus mode, TXT + DOCX export.
- Settings completion: autosave interval, notifications, interface font
  size, keyboard layout selector, on-screen keyboard defaults.
- Document manager: full CRUD on `documents` (new/open/save-as/rename/
  delete with confirmation/search/recents); recents open in the editor.
- On-screen keyboard shell (ui/keyboard_widget.py): clickable QWERTY,
  docked + floating (resizable, always-on-top), size selector, layout
  selector. Wired through engine/keyboard/engine.py
  (`KeyboardEngine`: press_key/backspace/commit/set_layout) — Phase 2 is
  DIRECT insertion; phonetic composition is Phase 3's job, keeping the
  interface unchanged.
- Deps added: python-docx==1.1.0.
- Tests: 46/46 pytest (13 Phase 1 + 33 new), smoke 49/49. Verified by
  coordinator re-run (46 passed, smoke OK).
- Known limits: Amharic typing is direct insertion only (one key = one
  base syllable, no composition); Keyboard nav page still a placeholder;
  DOCX export is plain paragraphs; find/replace is plain text.
- Doc: docs/phase2.md

## Phase 3 — Amharic keyboard engine (2026-12-05) — DONE, verified
- Real phonetic composition engine (`engine/keyboard/engine.py`):
  longest-match parsing, pending-input buffer, GFF-compatible mapping
  loaded from `keyboard_layouts/amharic/phonetic.json` (33 families,
  digraph/capital aliases, standalone vowels, Ethiopic punctuation and
  numerals). Public interface unchanged (`press_key` / `backspace` /
  `commit` / `set_layout`); new read-only `pending_raw` / `pending_text`
  and `flush()` added. Apostrophe rule (GFF), step-by-step backspace,
  commit boundaries (Space/Enter/Tab/Escape/punctuation), no timeout.
- Corrections vs the brief's examples, verified against GFF/Keyman:
  S is ጸ (ሠ is `ss`), K is ኸ (ቀ is q/Q), X is ሸ (ኀ is `hh`).
  `tch`/`dz` intentionally not implemented (unverified; they split
  naturally). Labialised families have 7 orders; their wa form is the
  labialised one (qua → ቋ).
- Keyboard nav page (`ui/keyboard_page.py`): layout selector, live
  test-typing area with pending vs committed display, Commit/Clear,
  fidel reference table from the JSON. On-screen keyboard labels now
  the 6th-order fidel from the layout data, with a pending line above
  the keys; arrows/Escape flush pending first. Editor page unchanged.
- Deps added: none.
- Tests: 682 passed (46 Phase 1–2, 2 updated for composition
  semantics, + 636 new in `tests/test_keyboard_phase3.py`: every family
  x every order from the JSON, digraphs, apostrophes, punctuation/
  numbers both systems, capitals, backspace steps, longest-match,
  boundaries, layout switching, JSON editability, fallback);
  smoke 60/60 (was 49).
  Verified by re-run (exact counts in the Phase 3 report).
- Known limits: not run on Windows yet; physical-keyboard typing into
  the editor still bypasses the engine (system-wide composition is
  Phase 4); no composition timeout (deliberate); pending syllable
  shows in the keyboard's pending line, not inline in the editor.
- Coordinator verification (2026-12-05): re-ran full suite — 682 passed,
  smoke OK. Spot-checked the engine directly (layout id
  `amharic_phonetic`, Shift+key capitals, flush() for pending): L family
  all 8 orders correct; GFF examples ጤናይስጥልኝ / አማርኛ / ሠላም / ፀሐይ /
  ገብርኤል exact; capitals S=ጽ K=ኸ X=ሸ; punctuation ፡ ። ፣ ፤;
  numbers #2026 → ፳፻፳፮; backspace steps lie→li→l correctly.
- Doc: docs/phase3.md

## Phase 4 — Windows input integration (2026-12-05) — DONE, verified headlessly (Linux)
- Keyman vs TSF investigated and decided (docs/phase4.md): Keyman
  route for system-wide typing; full native TSF TIP is a separate
  C++ milestone, not faked. Keyman is free/open-source (MIT since
  v10); current 18.0; `kmc` CLI compiler 18.0.255.
- Keyman generator (`engine/windows/keyman_export.py`, pure Python):
  builds `keyboard_layouts/amharic/geezflow.kmn` (10,554 lines,
  564,254 bytes) from `phonetic.json` — engine and keyboard can never
  drift. Covers all 33 families x 8 orders, digraphs, capitals,
  apostrophe rule, Ethiopic punctuation and numerals. `kmc` compiles
  it with zero hints/warnings (.kmx 642,994 bytes, built in /tmp, not
  shipped). Numerals use an invisible `dk(num)` anchor deadkey — the
  test simulator caught a real suffix-matching bug without it (the
  234-rule firing inside 12345 produced a wrong Ethiopic number);
  5+-digit numbers now degrade to covered prefix + Western digits
  (#12345 -> ፲፪፻፴፬5). No .kmp package (needs Keyman Developer on
  Windows — NOT done here).
- System tray (`engine/windows/system_tray.py`): icon + 7-item menu
  (Open, Quick Typing, Voice Typing, Show/Hide Keyboard, Switch
  Language, Settings, Exit), all performing their real actions;
  close hides to tray when enabled.
- Global shortcuts (`engine/windows/shortcut_manager.py`): Windows
  `RegisterHotKey` via ctypes (no keyboard hook), platform-guarded;
  default Ctrl+Alt+A, configurable in Settings, stored in SQLite.
- Language switching: one shared state (English / Amharic phonetic)
  across editor, on-screen keyboard, tray and hotkey; status bar +
  tray label follow.
- Startup with Windows (`engine/windows/startup.py`): HKCU Run key,
  value `GeezFlow` = quoted exe path, platform-guarded; Settings
  toggle (default off).
- Physical-keyboard composition in the editor: key presses route
  through `KeyboardEngine` with the pending syllable underlined
  inline; Backspace steps through pending; Escape/arrows flush;
  English passes Latin through; layout switch flushes pending.
  One existing test updated (`test_typing_undo_redo` now types in
  English, preserving its undo/redo intent).
- Deps added: none.
- Tests: 1,407 passed (682 pre-existing + 725 new in
  `tests/test_windows_phase4.py`, incl. a .kmn rule simulator that
  proves the generated keyboard types like the engine); smoke 81/81
  (was 60).
- Known limits: NOTHING in this phase has run on Windows —
  system-wide typing in Word/Notepad/Chrome, hotkey firing, tray
  visibility, and the registry write are all UNVERIFIED (exact
  checklist in docs/phase4.md §9). 5+-digit numerals incomplete;
  bare `#` + Enter/Tab/arrows loses the `#`; backspace inside a
  numeral then more digits diverges; undo mid-composition drops
  pending input. Startup points at `sys.executable` from source.
- Coordinator verification (2026-12-05): re-ran full suite — 1,407
  passed, smoke OK. Confirmed geezflow.kmn exists (564,254 bytes) with
  the UNVERIFIED header and the Keyman decision + checklist in
  docs/phase4.md.
- Doc: docs/phase4.md

## Phase 5 — Voice typing + free local ASR (2026-12-05) — DONE, verified headlessly (Linux)
- Model verification first (docs/phase5.md §1): 6 candidates checked
  live on Hugging Face (license, exact byte size, format, runtime).
  Shook Tiny (Apache-2.0, ~153 MB) RECOMMENDED; stock Whisper
  tiny/small (MIT, ~78/~486 MB) offered; Shook Medium NOT offered
  (no license stated anywhere); SaarAI v3 (CC-BY-4.0, ~3.1 GB) NOT
  offered (no backend — needs transformers+torch+kenlm); an
  unofficial CT2 conversion NOT offered (unverifiable provenance).
- Real backend: faster-whisper 1.2.1 (CTranslate2, CPU int8) behind
  an ASREngine interface (load/transcribe/transcribe_segments/
  unload/is_available); no model at startup; loads only when
  transcription runs, unloads after; background QThread; finalised
  segments only. Shook Tiny needs a one-time ct2-transformers-
  converter step (transformers+torch NOT runtime deps — ~800 MB);
  the manager runs it or shows the exact setup command.
- Real-audio proof (FLEURS Amharic clip am-001, reference text on
  record): converted Shook Tiny int8 output was nearly exact (5/8
  words exact, 3 off by 1-2 letters — single clip, not a benchmark);
  stock tiny outputs Latin transliteration, stock small outputs
  Hebrew-script garbage — both recorded verbatim. Silence without
  VAD hallucinates repeated Amharic words; with VAD it returns
  empty (smoke asserts this). Only WAV input (PyAV 19 breaks
  faster-whisper 1.2.1 file decoding — GeezFlow decodes WAV itself).
- Voice Typing page: real mic list (none on this VM → honest error),
  mic test + live level meter, big mic button, pause really pauses,
  Stop writes the WAV then transcribes, Cancel discards, Retry
  keeps the recording, Insert into document at cursor, Copy.
  Results save to transcriptions and show in dashboard recents.
- Model manager: download (resumable, interruptible, progress),
  install, select (active model), remove, full verified details;
  downloads to user-data models folder only, never bundled.
- Deps added: faster-whisper==1.2.1, sounddevice==0.5.2,
  numpy==2.3.4.
- Tests: 1,442 passed (1,407 pre-existing + 35 new in
  tests/test_voice_phase5.py: recorder state machine, no-mic
  enumeration, WAV helpers, registry verification, model store
  vs local HTTP test model, real-backend silence + Amharic clip,
  Shook Tiny clip + silence gated on GEEZFLOW_SHOOK_CT2_DIR,
  voice-page pipeline with a labelled test-double engine + fake
  capture, manager download→install→select→remove); smoke 93/93
  (was 81).
- Known limits: NOTHING in this phase has run on Windows (mic,
  download/install, tray voice item all UNVERIFIED); Shook Tiny
  install needs the one-time conversion tools; WAV only; no live
  streaming dictation; downloads track HF main (no SHA pinning);
  no backend for SaarAI v3; no license for Shook Medium.
- Coordinator verification (2026-12-05): libegl1 reinstalled properly
  (1.7.0, apt recovered — the /tmp/egl-shim is no longer needed).
  Re-ran full suite — 1,440 passed, 2 skipped (the gated Shook
  real-audio tests), smoke OK. Note: the count above should read 1,440
  passed + 2 skipped, not 1,442 passed. Spot-checked the registry
  (6 entries, 3 offered: Shook Tiny Apache-2.0, Whisper tiny/small MIT)
  and the FLEURS fixture + docs/phase5.md verification table.
- Doc: docs/phase5.md

## Phase 6 — Long-form transcription (2026-12-05) — DONE, verified headlessly (Linux)
- FFmpeg decision (docs/phase6.md §1): **PyAV pinned to 18.1.1**.
  Verified headlessly: av 18 accepts faster-whisper's
  `metadata_errors` keyword and decodes MP3/M4A/FLAC/OGG to the right
  duration; it satisfies faster-whisper's `av>=11` and ships Windows
  (cp311-abi3) + Linux wheels, so no system ffmpeg is needed.
  imageio-ffmpeg evaluated and rejected (its Windows binary is ~87 MB
  vs av's ~29 MB wheel, already a faster-whisper dependency);
  static-ffmpeg and system ffmpeg rejected (runtime download /
  not present on stock Windows). Trade-off recorded: the pin bets a
  future faster-whisper won't require av>=19.
- Audio import (`engine/transcription/audio_import.py`): probe/decode
  for WAV (stdlib, no PyAV), MP3, M4A, FLAC, OGG and other
  FFmpeg-supported formats; per-window decode (WAV via `wave.setpos`,
  others via PyAV seek + trim) so a long file is never loaded whole;
  streaming `decode_to_wav` for the playback cache. Verified formats
  with real files: WAV/MP3/M4A/FLAC/OGG; anything else accepted by
  suffix is unverified and fails loudly if PyAV cannot decode it.
- Chunked pipeline (`chunker.py` + `pipeline.py`): 30 s chunks, 5 s
  overlap (Whisper's native window; ~1–2 sentences of shared
  context), step 25 s, last chunk ends exactly at the duration.
  Dedup by ownership windows (boundary at each overlap midpoint;
  segment kept from the chunk whose window holds its midpoint).
  Progress callback, Cancel (keeps finished chunks), Pause between
  chunks, failed chunk retried once then recorded with its time
  range, resume from saved done-chunks. One chunk (~2 MB) in RAM max.
- Workspace (`ui/transcription.py`, replaces the placeholder, wired
  into sidebar + dashboard card): import (picker + drag-drop), file
  info, project list (reopen/resume/delete), Start/Resume/Pause/
  Cancel, progress + status, playback (play/pause/seek, click a
  segment to jump), segments table (editable text), full-transcript
  editor (one segment per line, Apply needs a matching line count),
  search + replace-all, export TXT/DOCX/SRT/VTT/JSON, Copy, Insert
  into document. Playback streams a temp WAV cache in 256 ms blocks
  (~32 KB/s on disk; 1 h ≈ 115 MB); position is clock-based.
- Projects (`project.py` + `database.py`): `transcription_chunks`
  table + 5 new columns on `transcriptions` (migrated for old DBs);
  chunk results saved the moment they finish; stored transcript is
  always rebuilt from merged segments. No auto-correction; edits are
  the user's own, stored in the segments.
- Real-backend finding (docs/phase6.md §5, deterministic tiny at
  temperature=0 — the default temperature list samples, so runs
  differ): chunked vs whole-file is NOT word-identical, because the
  model transcribes the same audio differently per context window
  (whole: 64 words, chunked: 67, both deterministic). Exact dedup is
  proven with the labelled test-double engine (34 segments on the
  2 s grid, no dups/losses). Two honest bounds recorded: long
  segments spanning a boundary can duplicate a few words, and the
  model itself missed ~2.5 s of speech at one boundary in the test
  run (audio verified present — a model miss, not a pipeline drop).
- Deps added: av==18.1.1 (pinned; was already a faster-whisper
  transitive dep).
- Tests: 1,504 passed + 2 skipped (1,440 pre-existing + 64 new in
  tests/test_transcription_phase6.py: import per format, chunking
  math, merge/dedup, pipeline cancel/retry/resume/pause, real-backend
  structural check, exports round-trips, playback state machine,
  project save/recovery + old-DB migration, page end-to-end);
  smoke 106/106 (was 93).
- Known limits: NOTHING in this phase has run on Windows (import,
  playback, whole workspace UNVERIFIED); chunked ≠ whole-file
  word-for-word with stock tiny; only WAV/MP3/M4A/FLAC/OGG verified
  with real files; playback position is clock-based; no speaker
  labels, no auto-correction, no streaming.
- Coordinator verification (2026-12-05): re-ran full suite — 1,504
  passed, 2 skipped, smoke OK. Spot-checked: plan_chunks(66.54) →
  [(0,30),(25,55),(50,66.54)] (5 s overlap, last ends exactly at
  duration); SRT export format correct with Ethiopic text; av==18.1.1
  pinned; fixtures for all five verified formats present.
- Doc: docs/phase6.md

## Phase 7 — Smart writing: personal dictionary + Script Writer (2026-12-05) — DONE, verified headlessly (Linux)
- Personal dictionary (`engine/dictionary/dictionary.py`, SQLite
  `dictionary` table): entry types word / name / term / expression /
  abbreviation / correction; every entry has term, type, expansion,
  note, created date; add/edit/delete (delete with confirmation),
  search, list by type. Import/export JSON + CSV with round-trip
  fidelity (import never overwrites or duplicates; bad rows reported,
  rest still imports). **No built-in Amharic wordlist — the dictionary
  starts empty and grows only from the user's entries** (said in docs
  and in the UI empty state).
- The hard rule, enforced by design: **corrections are NEVER applied
  silently.** The engine only finds and proposes. The editor's
  autocorrect is opt-in (Settings toggle, default OFF) and only for
  the user's own correction rules, one word at a time at a boundary,
  one undo step — Ctrl+Z restores the original, and a suppression
  flag stops autocorrect re-applying it after the undo (found by
  test). Abbreviations expand only on explicit Tab/Enter accept of a
  suggestion popup (plus a status-bar hint showing exactly what will
  be inserted); word completions are the same popup offer, never an
  insertion.
- Dictionary page (`ui/dictionary.py`): searchable, type-filtered
  list, add/edit/delete dialogs, import/export buttons, and a test
  area showing matching suggestions and the exact abbreviation
  expansion.
- Script Writer (`ui/script_writer.py`): reuses the Quick Typing
  `EditorPage` (embedded, workspace `"script"`) — no duplicated
  editor. Adds: word-count goal with live progress (default 500,
  stored in settings), paragraph move up/down + split at cursor
  (both real, one undo step each), autosave + recovery (scripts are
  `documents` with workspace `"script"`, listed and reopened),
  search/replace, TXT/DOCX export, focus mode, on-screen keyboard
  toggle, and a voice-typing button whose result is routed back into
  the script (one-shot target in the main window). No AI generation,
  no paid services.
- Transcription "Check against dictionary": scans a finished
  transcript for the user's correction rules, lists each match as a
  suggestion (original → suggested, with context and timestamp) to
  accept/reject one by one or reject all; accepting edits the segment;
  the pre-correction segment texts are stored in the project record
  (new `pre_correction_transcript` column, migrated) and "Restore
  original ASR text" brings them back.
- Deps added: none.
- Tests: 39 new in `tests/test_dictionary_phase7.py` (engine CRUD/
  search/suggestions/abbreviations/corrections/import-export,
  editor popup + explicit accept + autocorrect off/on/undo, dictionary
  page, transcription accept/reject/restore, script writer goal/move/
  split/save/recovery/export/voice routing); smoke 131/131 (was 106).
- Known limits: not run on Windows yet; popup is a plain prefix list
  (no fuzzy matching/ranking/learning); autocorrect only at word
  boundaries for whole words; transcription suggestions are
  word-level only (multi-word rules never match); pre-correction text
  is captured on the first dictionary check; the script goal is one
  workspace-wide target, not per script; programmatic editor.undo()
  bypasses the autocorrect-undo suppression (user paths covered).
- Coordinator verification (2026-12-05): worker's full-suite log
  (~/workspace/full-suite-phase7.log) shows 1,543 passed, 2 skipped,
  EXIT=0. Re-ran Phase 7 tests myself — 39 passed — and smoke OK.
  Spot-checked the dictionary engine directly: suggestions,
  abbreviation expansion, and correction with title-case handling
  (Teh→The, TEH keeps the stored form) all correct.
- Doc: docs/phase7.md

## Phase 8 — Performance and quality (2026-12-05) — DONE, verified headlessly (Linux)
- Measured first, then optimised (docs/phase8.md §1): startup import
  0.61 s → 0.13–0.19 s, import+create ~1.05 s → ~0.52–0.62 s, idle RSS
  ~122 MB → ~101 MB; keystroke on a 1 MB / 10,000-paragraph document
  ~145 ms → 0.38 ms. Open (51 ms), recount (17 ms) and save (8–12 ms)
  on the large doc were already fine; the 10-minute pipeline's memory
  was already bounded (+0.2–3.8 MB over 24 chunks) — no fix invented.
- Startup: numpy now loads lazily (audio.py / recorder.py /
  audio_import.py: TYPE_CHECKING + local imports); the Voice Typing
  page no longer enumerates microphones in __init__ (sounddevice no
  longer loads at startup — refresh() on navigate does it).
  faster-whisper, av and python-docx were already lazy. Proven by a
  fresh-subprocess test asserting all five absent from sys.modules.
- Low-memory mode (new Settings toggle, default OFF, SQLite): ASR
  model unloaded after every transcription run (pipeline keep_loaded
  + engine reuse in normal mode — second run with the same model
  skips load()); playback cache capped at the first 10 minutes
  (decode_to_wav max_seconds); autosave floored at 60 s; counts
  debounce 150 → 500 ms; cached engine evicted on toggle. Each
  behaviour tested individually.
- Large documents: the bottleneck was _current_word_range() doing a
  whole-document toPlainText() + regex per keystroke (~130 ms);
  now block-local (512-char window), autocorrect tail-only, pending
  check span-only. DOCX export of the 1 MB doc (3.3–4.9 s) recorded
  as a known limit, not fixed (one-off action).
- Bug fixes: programmatic editor.undo() now suppresses the
  autocorrect re-apply (suppression moved into _EditorTextEdit's
  undo()/redo()); voice-typing activity log no longer records the
  first line of recognised text (found in the privacy audit).
- Privacy audit: no telemetry/analytics identifiers in the app's own
  code (test scans the tree every run); only network use is
  urllib in model_store.py (user-initiated model downloads) plus
  faster-whisper's internal Hub use when loading a model; activity
  log holds event metadata only, never document/transcript text.
  PRIVACY.md updated with the audit result.
- Deps added: none. requirements.txt unchanged.
- Tests: 16 new in tests/test_performance_phase8.py (startup
  subprocess, low-memory behaviours, large-doc timings, long-audio
  bounded memory, privacy audit, undo fix); smoke 138/138 (was 131).
- Known limits: all numbers are Linux measurements on this VM —
  no Windows performance claimed; DOCX export of very long docs is
  slow; Windows-only items (Keyman gaps, hotkey, tray, registry)
  still unverified.
- Coordinator verification (2026-12-05): worker's full-suite log
  (/tmp/phase8_full_suite2.log) shows 1,559 passed, 2 skipped,
  EXIT=0. Re-ran Phase 8 tests myself — 16 passed — and smoke OK.
  Spot-checked the lazy-import claim in a fresh subprocess: none of
  numpy / sounddevice / faster_whisper / av / docx is in sys.modules
  after importing app.application.
- Doc: docs/phase8.md

## Phase 9 — Windows release packaging (2026-12-05) — DONE on Linux, Windows installer UNPROVEN (first CI run is the proof)
- Single version source (`app/_version.py`, "0.1.0"): re-exported
  as `APP_VERSION`, shown in the window title + Settings footer,
  read by `geezflow.spec`, matched by the `.iss` `#define`
  (test-enforced). New `app/paths.py::resource_path()` (stdlib
  only): project root in dev, `sys._MEIPASS` when frozen — all
  three shipped-data lookups (phonetic.json, model_registry.json,
  ui/themes) now go through it. This fixed a real silent-failure
  risk found while writing the spec: `__file__`-relative paths do
  not resolve in a bundle, and both failure modes are silent
  (empty stylesheet, keyboard fallback mapping).
- PyInstaller spec (`geezflow.spec`): app/main.py, windowed,
  one-folder bundle, explicit hidden imports (PySide6,
  faster-whisper/ctranslate2/onnxruntime, av, sounddevice, numpy,
  docx), data files (layouts incl. geezflow.kmn, themes, registry,
  LICENSE, README.md), no model / tests / docs / .venv bundled.
  Validated on Linux in a scratch venv (pyinstaller==6.22.3):
  build SUCCEEDED, 495 MB bundle (av.libs 101 MB, PySide6 100 MB,
  ctranslate2.libs 83 MB, onnxruntime 35 MB); frozen binary ran
  offscreen 12 s with no traceback and logged "Application
  started / GeezFlow 0.1.0"; frozen simulation against the real
  bundle proved theme applies, engine loads the real JSON
  (not fallback), registry loads 6 entries. Proved
  `sys._MEIPASS` = `<bundle>/_internal` with a probe build.
  Linux-only warnings: missing libxcb-*.so (xcb plugin only).
  This validates the spec, NOT Windows behaviour.
- Inno Setup script (`installer/geezflow.iss`): {autopf}\GeezFlow,
  LicenseFile, desktop + Start Menu icons, uninstaller, "Run
  GeezFlow" after install, output installer/output/GeezFlowSetup.exe.
  Checked structurally only (Inno is Windows-only). Installer size
  is an ESTIMATE (~200–350 MB compressed) until CI uploads one.
  No .ico yet, no code signing (SmartScreen will warn).
- Workflow (`.github/workflows/build-windows.yml`): push to main,
  v* tags, manual dispatch; windows-latest: pytest → smoke →
  PyInstaller 6.22.3 (pinned) → Inno Setup 6.7.1 via Chocolatey
  (pinned; rationale in the workflow) → ISCC → artifacts
  (setup.exe + raw folder) every run → GitHub Release on v* tags.
  ci.yml updated (apt-get update, libportaudio2, fixture comment).
- Fixtures vs the push (SOLVED): the 6 binary fixtures cannot be
  pushed (push_files is UTF-8-only) and are now .gitignore'd.
  `tests/fixtures/fetch_fixtures.py` downloads the real FLEURS
  am-001 clip from its commit-pinned Hugging Face URL
  (addisai/amharic-tts-benchmark, verified: downloaded SHA-256
  matches the Phase 5–6 fixture exactly) and derives mp3/m4a/
  flac/ogg (PyAV) + the x8 clip (wave module); format/chunking/
  pipeline/playback/page tests now use GENERATED tone audio and
  never need the download; real-audio tests skip cleanly offline.
  Proof: with all 6 fixtures moved aside, Phase 6 + the real
  Phase 5 clip test passed 65/65 in 45 s, re-downloading the base
  WAV (SHA-256 exact) and re-deriving the rest (x8 SHA-256 exact;
  mp3/m4a/flac/ogg differ in bytes from the old ffmpeg originals
  but pass identical assertions).
- Deps added: none at runtime. Build-only: PyInstaller 6.22.3,
  Inno Setup 6.7.1 — neither in requirements.txt.
- Tests: 26 new in `tests/test_packaging_phase9.py` (spec, version,
  .iss, workflows, fixtures, frozen paths, .gitignore); smoke
  147/147 (was 138; +9 Phase 9 checks). Full suite (run once at
  the end of the phase): **1,585 passed, 2 skipped in 3,760.89 s
  (1:02:40)**, EXIT=0 — exactly the Phase 8 baseline (1,559 + 2)
  plus the 26 new Phase 9 tests, no regressions.
- Known limits: NOTHING Windows has been proven (see
  docs/phase9.md §6 checklist for the first CI run); installer
  size estimated; no .ico; unsigned; VM ran ~20× slower after a
  mid-phase restart and one Phase 8 test failed once in a loaded
  combined run, then passed in isolation and on clean re-run
  (55/55) — recorded as a timing flake, no Phase 9 change
  touches that path.
- Doc: docs/phase9.md
- Coordinator verification (2026-12-05, ~22:40 EAT): packaging
  tests 26/26, smoke 147/147, targeted re-run of the suites
  touching Phase 9 files (keyboard, voice, transcription,
  dictionary, performance, editor) 810 passed, 2 skipped in
  23:24, EXIT=0. Spot-checked: geezflow.spec / geezflow.iss /
  build-windows.yml present and parsing, version 0.1.0 consistent,
  fixtures gitignored, resource_path wired into the engine.
- PUSH STATUS — NOT PUSHED (2026-12-05, ~22:55 EAT): repo
  https://github.com/eshetudessalegn3-dev/geezflow re-checked
  empty immediately before pushing. Manifest ready
  (/tmp/geezflow-push-manifest — regenerate if /tmp was wiped:
  97 files, 1.48 MiB UTF-8, only the 6 binary fixtures excluded).
  The `github push-files` write triggered an approval card that
  TIMED OUT (approval_expired,
  connector-attempt-1789a3e0e2b1a02a912817b990ba24bffa444628757df1a3ae1a42ce31372752)
  — the action was NOT performed and the repo is still empty.
  Do NOT retry until the user approves; the card may remain
  available for a later approval.
