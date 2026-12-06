# GeezFlow

**Amharic Typing, Made Effortless.**

GeezFlow is a free, open-source, offline-first Windows desktop application
for Amharic typing, voice typing and transcription. It is built for
students, teachers, writers, journalists, office workers, researchers and
content creators who write long Amharic documents.

> **Status: Phase 9 (Windows installer) complete — packaging is
> built by GitHub Actions; the first Windows CI run is the proof
> that remains (see `docs/phase9.md` §6).**
> The Quick Typing editor works (typing, find/replace, autosave,
> TXT/DOCX export), the document manager does real CRUD with
> search, Settings is complete for general sections, and a
> clickable on-screen keyboard (docked and floating) types into
> the editor through the phonetic composition engine — physical
> keys compose too, with the pending syllable underlined inline.
> System-wide typing is provided as a generated Keyman keyboard
> (`keyboard_layouts/amharic/geezflow.kmn`, from the same mapping
> the engine uses) for free Keyman for Windows — **UNVERIFIED on
> Windows**: it compiles cleanly and its rules are proven against
> the engine headlessly, but nobody has typed with it in
> Word/Notepad/Chrome yet. The app also has a system tray, a
> global language-switch hotkey (Ctrl+Alt+A), and a start-with-
> Windows toggle — the hotkey firing and the registry write also
> await Windows verification. Voice typing works with a free
> local model (faster-whisper, CPU): the model manager downloads
> Shook Tiny (Amharic) or stock Whisper tiny/small on demand,
> and the Voice Typing page records, transcribes in the
> background and inserts the text into the editor — **also
> UNVERIFIED on Windows** (no microphone run yet; Shook Tiny
> needs a one-time conversion step, see `docs/phase5.md`). The
> Transcription workspace imports long audio files (WAV, MP3,
> M4A, FLAC, OGG), transcribes them chunk by chunk in the
> background with pause/cancel/resume, and gives an editable
> timestamped transcript with playback and TXT/DOCX/SRT/VTT/JSON
> export — **also UNVERIFIED on Windows** (no MP3 import or
> playback run yet; see `docs/phase6.md` for the verified formats
> and the chunked-vs-whole finding). The personal dictionary and
> Script Writer (Phase 7) are done too. Phase 8 measured the app
> first, then made startup faster (heavy libraries load only on
> first use — import ~0.6 s → ~0.15 s, idle memory ~122 MB →
> ~101 MB on Linux), fixed a real typing bottleneck on large
> documents (~145 ms → ~0.4 ms per keystroke on a 1 MB document),
> added an opt-in Low-memory mode (Settings), and audited privacy
> (no telemetry; the only network use is user-initiated model
> downloads). Phase 9 packages the app for Windows: a PyInstaller
> bundle (`geezflow.spec`) wrapped by an Inno Setup installer
> (`installer/geezflow.iss`), built by GitHub Actions on every push
> to `main` and released as `GeezFlowSetup.exe` on `v*` tags — the
> installer itself is still awaiting its first Windows CI run and
> a real Windows install test. The remaining work is Phase 10 —
> GitHub release.

## What it does today (Phase 4)

- Professional Windows-style interface: sidebar, top bar, status bar
  with live word/character/paragraph counts from the editor
- Home dashboard with feature cards that navigate to real pages, and
  recent documents that open in the editor when clicked
- Quick Typing editor: Amharic/English typing, undo/redo, find and
  replace, live counts, debounced autosave, font size and line
  spacing, focus mode, TXT and DOCX export
- Real document manager: new, open, rename, delete (with
  confirmation), search by title/content; autosaved drafts appear here
- On-screen QWERTY keyboard (docked below the editor or floating),
  English / Amharic phonetic layouts, adjustable size; every key
  inserts real text through the keyboard engine
- Amharic phonetic composition everywhere it types: the engine
  (33 families × 8 orders, digraphs, capitals, apostrophe rule,
  Ethiopic punctuation and numerals from `phonetic.json`) drives
  the on-screen keyboard and the physical keyboard — the pending
  syllable shows underlined inline in the editor, Backspace steps
  through it, Escape/arrows flush it
- System-wide typing via a generated Keyman keyboard
  (`keyboard_layouts/amharic/geezflow.kmn`): install free Keyman
  for Windows and import it — **UNVERIFIED on Windows** (compiles
  clean with `kmc` 18.0, rules proven against the engine
  headlessly; see `docs/phase4.md` §9 for the checklist)
- System tray with working menu (Open, Quick Typing, Voice
  Typing, Show/Hide Keyboard, Switch Language, Settings, Exit);
  closing the window hides to tray when enabled
- Global language-switch hotkey (Ctrl+Alt+A, configurable in
  Settings) via Windows `RegisterHotKey` — **hotkey firing
  UNVERIFIED on Windows**
- Start with Windows toggle (Registry Run key) — **registry
  write UNVERIFIED on Windows**
- Working Settings page: theme (dark/light), language (English/አማርኛ),
  autosave + interval, notifications, interface font size, keyboard
  layout/visibility/size, default workspace — all saved in local
  SQLite and persistent
- Voice typing (Phase 5): microphone selection, mic test with live
  level meter, record / pause / resume / stop / cancel, background
  transcription with the free local faster-whisper backend (CPU,
  int8, VAD-filtered), editable recognised text, Insert into
  document at the cursor, Copy, Retry that keeps the recording;
  results save to the transcriptions history and dashboard recents
- AI Models manager (Phase 5): download (resumable, with progress),
  install, select and remove free local speech models — Shook Tiny
  (Amharic, recommended) and stock Whisper tiny/small — with
  verified licenses, sizes and quality notes; Shook Medium and
  SaarAI v3 are listed but not offered (no license / no backend);
  nothing is bundled, downloads need your press and go to the
  user-data folder
- Transcription workspace (Phase 6): import long audio files (WAV,
  MP3, M4A, FLAC, OGG — decoded by pinned PyAV 18.1.1, see
  `docs/phase6.md`), chunked background transcription (30 s chunks,
  5 s overlap) with pause / cancel / resume from saved chunks,
  editable timestamped segments, click-to-jump playback, search and
  replace, TXT / DOCX / SRT / VTT / JSON export; results save to the
  transcriptions history and dashboard recents — **UNVERIFIED on
  Windows** (no MP3 import or playback run yet)
- Personal dictionary + Script Writer (Phase 7): your own vocabulary
  (custom words, names, technical terms, expressions, abbreviations,
  transcription-correction rules) with search, JSON/CSV import/export
  — it starts empty, there is no built-in wordlist. The editor offers
  completions and abbreviation expansions in a popup you accept with
  Tab/Enter — nothing is ever inserted silently. Autocorrect is
  opt-in (Settings, default OFF) and only for your own correction
  rules, one undo step (Ctrl+Z restores the original). The
  Transcription workspace can check a finished transcript against
  your correction rules and lists each match as a suggestion to accept
  or reject, keeping the original ASR text restorable. The Script
  Writer reuses the Quick Typing editor with a word-count goal and
  live progress, paragraph move/split, autosave + recovery as
  `script` documents, and a voice-typing button that inserts the
  result into the script — **UNVERIFIED on Windows**
- Real History page showing the activity log from the local database
- Honest empty states everywhere: no fake documents or fake activity

## What is coming

| Phase | Feature | Status |
|-------|---------|--------|
| 2 | Quick Typing editor + document manager | done |
| 3 | Amharic phonetic keyboard engine + on-screen keyboard | done |
| 4 | System-wide Windows typing (Keyman keyboard, tray, hotkey, startup) | done, Windows behaviour UNVERIFIED |
| 5 | Voice typing + model manager (free local ASR) | done, Windows mic run UNVERIFIED |
| 6 | Long-form audio transcription | done, Windows import/playback UNVERIFIED |
| 7 | Script Writer + personal dictionary | done, Windows behaviour UNVERIFIED |
| 8 | Performance and quality pass | done |
| 9 | Windows installer (Inno Setup) | done — first Windows CI run still to prove it |
| 10 | GitHub release | to do (push a `v*` tag; see `installer/README.md`) |

## Install it (Windows users — no technical steps)

1. Go to the
   [Releases page](https://github.com/eshetudessalegn3-dev/geezflow/releases).
2. Download **`GeezFlowSetup.exe`** from the latest release.
3. Double-click it and follow the wizard. That is everything —
   no Python, no Command Prompt, no extra downloads. GeezFlow
   lands in `C:\Program Files\GeezFlow` with a Start Menu entry.
4. Open GeezFlow → **AI Models** and download a speech model
   (Shook Tiny, Amharic, is recommended) — models are not in the
   installer and are only ever downloaded when you press Download.

## Run it from source (Windows, developers only)

```bat
git clone https://github.com/eshetudessalegn3-dev/geezflow.git
cd geezflow
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python -m app.main
```

Requires Python 3.11+ and Windows 10/11. No account, no paid API, no
cloud service. All data stays in `%APPDATA%\GeezFlow`.

## Run it (Linux, for development)

```bash
python3 -m venv .venv
.venv/bin/activate
pip install -r requirements.txt
QT_QPA_PLATFORM=offscreen python -m pytest tests/ -v   # headless tests
QT_QPA_PLATFORM=offscreen python -m app.main           # headless launch
```

## Tech stack

- Python 3.11+, PySide6 (Essentials only — no WebEngine)
- SQLite for local storage, JSON for layouts/config
- pytest for tests

## Privacy

Local-first by design: documents, settings and activity live in a local
SQLite file. No analytics, no uploads, no account. Speech models are
downloaded only with your permission, starting in Phase 5.

## License

MIT for the original GeezFlow code. Third-party licenses are listed in
`THIRD_PARTY_NOTICES.md` as dependencies are added.
