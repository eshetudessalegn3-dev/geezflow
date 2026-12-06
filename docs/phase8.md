# Phase 8 — Performance and quality (2026-12-05)

**Status: DONE on Linux, verified headlessly. Nothing in this phase
has run on Windows yet — every number below is a Linux measurement
on this VM (1.5 shared vCPUs, 6 GB RAM, offscreen Qt) and is labelled
as such. Do not quote these numbers as Windows performance.**

Phase 1–7's 1,543 tests (+ 2 skipped) still pass; Phase 8 adds 16 new
tests (1,559 passed + 2 skipped total), and the smoke runner grows
from 131 to 136 checks, all passing.

Rule followed throughout: **measure first, then optimise, then
verify**. Every claimed gain below has a before/after number from
the same measurement script; nothing was optimised on a hunch.

## 1. Baseline (measured before any change)

Measured with `/tmp/phase8_baseline.py` (kept out of the repo — it is
a measurement script, not a product test) on this VM, offscreen.
Two runs before the fix; the numbers below are the second run
(the first was 0.759 s import / 0.515 s create — same order).

| Measurement | Before | After | Verdict |
|---|---|---|---|
| `import app.application` | 0.61 s | 0.13–0.19 s | Fixed (§2) |
| `create_app()` + show | 0.44 s | 0.38–0.43 s | Fixed (§2) |
| Total startup (import + create) | ~1.05 s | ~0.52–0.62 s | ~2× faster |
| Idle RSS after startup | ~122 MB | ~101 MB | −21 MB |
| Heavy modules loaded at startup | numpy, sounddevice | none | Fixed (§2) |
| venv size on disk (`.venv`) | 705 MB | 705 MB (unchanged) | See §1.1 |
| Large doc open (0.85 MB, 10k paras, 150k words) | 0.051 s | 0.047 s | Already fine |
| Full recount (`update_counts`) | 17 ms | 17–21 ms | Already fine |
| Single keystroke (insert + events) | **119.6 ms** | **2.9 ms** | Fixed (§4) |
| Keystroke handler path (×20 avg) | 145 ms | 0.38 ms | Fixed (§4) |
| Save (first, 1 MB create) | 0.008 s | 0.007 s | Already fine |
| Dirty autosave (1 MB rewrite) | 0.012 s | 0.010 s | Already fine |
| DOCX export of the 1 MB doc | 4.9 s | 3.3 s | Not fixed (§4.1) |
| 10-min pipeline: RSS growth during run | +3.8 MB | +0.2 MB | Already bounded (§5) |

### 1.1 Venv size (705 MB) — what it is, and why it was not shrunk

The venv is a *development* venv, not the shipped app: PySide6
245 MB, `av.libs` 101 MB, `ctranslate2.libs` 83 MB, onnxruntime,
numpy 43 MB + 27 MB libs, plus the system Python's packages that
leaked into the listing. Shrinking it would mean dropping
dependencies the app needs (PySide6, faster-whisper's runtime) or
rebuilding wheels — that is installer work (Phase 9), not a
Phase 8 optimisation. No dependency was added or removed in this
phase; `requirements.txt` is unchanged.

## 2. Startup: heavy libraries load only on first use

**Audit result.** Before the fix, two heavy libraries were already
lazy and stayed that way; two were not:

| Library | Before | After |
|---|---|---|
| faster-whisper | lazy (`load()` only) | unchanged |
| sounddevice | **eager** — `VoiceTypingPage.__init__` called `refresh()`, which enumerates microphones, which imports sounddevice + initialises PortAudio | lazy: the page no longer enumerates devices in `__init__`; `refresh()` (called when the user opens the page, and by the Refresh button) does it |
| av | lazy (`audio_import` imports it inside functions) | unchanged |
| numpy | **eager** — top-level `import numpy` in `engine/voice/audio.py`, `engine/voice/recorder.py`, `engine/transcription/audio_import.py`, all reachable from `app.application` via the page imports | lazy: `TYPE_CHECKING`-only import + a local import inside each function that touches samples |
| python-docx | lazy (inside `export_docx`) | unchanged |

**Proof.** `tests/test_performance_phase8.py::test_startup_lazy_imports_time_and_idle_memory`
spawns a fresh subprocess (sys.modules is process-global, so an
in-process check would see whatever earlier tests imported),
creates the app, and asserts `faster_whisper`, `sounddevice`,
`av`, `numpy` and `docx` are all absent from `sys.modules`,
startup < 5 s (measured ~0.52–0.62 s) and idle RSS < 300 MB
(measured ~101 MB). The smoke runner asserts the same module
absence right after app creation, before anything imports numpy.

## 3. Low-memory mode (new Settings toggle, default OFF)

Stored in SQLite as `low_memory_mode` (`"true"`/`"false"`,
default `"false"`; seeded by `DEFAULT_SETTINGS`). The Settings
page has a checkbox plus a hint that states exactly what the mode
does and does not do (see §3.6). Turning it on applies live via
`MainWindow._setting_changed` (editor + script writer re-read
their settings, the transcription page evicts its cached engine).

What the mode does — each behaviour implemented behind the
setting and tested individually:

1. **ASR model unloaded after every transcription run, never
   kept resident.** `ChunkedTranscriber` gained `keep_loaded`
   (default `False` — the old behaviour, unload in `finally`).
   In normal mode the transcription page passes
   `keep_loaded=True` and reuses the loaded engine for the next
   run (a second run with the same model skips `load()` entirely
   — the pipeline checks `is_loaded` + model path/id before
   loading); `close()` unloads it. In Low-memory mode the page
   passes `keep_loaded=False`, so the model is unloaded after
   every run. Tested: default run unloads (load 1 / unload 1);
   kept run stays loaded with no second load; `close()` unloads.
2. **Playback cache capped at the first 10 minutes of audio.**
   `decode_to_wav(..., max_seconds=600)` truncates the temp WAV
   (600 s ≈ 19 MB on disk, vs ~115 MB/hour uncapped); the player
   duration is capped the same way, so seeking past the cap stops
   at the cache end. Tested: a 65 s file capped at 10 s decodes
   to ~10 s; uncapped it decodes to ~65 s; the page reports 600 s
   for a 620 s project in Low-memory mode and the full length
   otherwise.
3. **Autosave interval floored at 60 s.** The user's setting is
   honoured above 60 s; below it Low-memory mode uses 60 s
   (`effective_autosave_interval_seconds`). Tested: interval 5 →
   60 s in Low-memory mode, 5 s otherwise; interval 120 stays 120 s.
4. **Editor live-count debounce raised to 500 ms** (from 150 ms).
   Tested through the Settings checkbox: 150 → 500 on toggle,
   back to 150 on untoggle.
5. **Any cached ASR engine is evicted the moment the mode is
   turned on.** `TranscriptionPage.refresh()` unloads and drops
   the cached engine when Low-memory mode is on; the run-finished
   handler does the same. Tested with a fake engine.

What the mode does **not** do:

* It does not change transcription quality, the chunking, or the
  model — only when the model is loaded/unloaded and how much
  audio the playback cache holds.
* It does not delete anything: documents, recordings, transcripts
  and the model files are untouched.
* It does not change the editor's behaviour except the count
  debounce and the autosave floor; typing, composition and
  autocorrect work identically.
* Voice Typing already unloaded its model after every job in both
  modes (its worker unloads in `finally`); Low-memory mode does
  not change that path.
* It does not preload anything in either mode — there is no
  preloading in the app to disable (models load only when a run
  starts; the playback cache is built only when the user presses
  Play).

## 4. Large documents: one real bottleneck, fixed

The baseline showed open (51 ms), full recount (17 ms) and save
(8–12 ms) were already fine for a ~1 MB / 10,000-paragraph
document — no work was invented there. The one real bottleneck
was **typing**: a single keystroke cost ~120–145 ms.

**Root cause (measured, not guessed).** `_current_word_range()`
ran `toPlainText()` + a regex `finditer` over *every word before
the cursor* on each keystroke, to find the word being typed for
the suggestion popup. On the 1 MB doc that was ~130 ms per
keystroke (measured directly: `_current_word_range` ×20 averaged
130 ms; `toPlainText` alone 2 ms; the regex 104 ms).

**Fix (`ui/editor_page.py`).** All three per-keystroke full-text
scans are now bounded:

* `_current_word_range()` is block-local: a word cannot span a
  line break, so the word before the cursor is always inside the
  cursor's block; only the last 512 characters of that block are
  scanned. 130 ms → 0.02 ms per call.
* `_maybe_autocorrect()` reads only the document's last character
  (via `QTextDocument.characterAt`) and the last 512 characters
  (via a cursor selection) instead of the whole text. Same trigger
  semantics as before (only when the document ends in a space /
  newline), same replacement.
* `_pending_display_intact()` reads only the pending span (via a
  cursor selection) instead of the whole document — it ran on
  every physical keystroke in the Amharic layout.

**Re-measured.** Keystroke handler path 145 ms → 0.38 ms (×20
average); single keystroke insert + events 119.6 ms → 2.9 ms.
`update_counts` is still a full recount (15–21 ms) but it is
debounced (150 ms, 500 ms in Low-memory mode), not per keystroke,
so it was left alone.

### 4.1 Not fixed: DOCX export of a 1 MB document (3.3–4.9 s)

Exporting 10,000 paragraphs through python-docx (`add_paragraph`
per line) takes several seconds. It is a one-off user action, not
a typing-path cost, and speeding it up would mean batching XML
writes inside python-docx — out of scope for this phase. It is
recorded here, not hidden.

## 5. Long audio: memory stays bounded (no fix needed)

A generated 10-minute WAV (600 s, 18 MB on disk) run through
`ChunkedTranscriber` with a test-double engine: 24 chunks, 312
segments, status `done`. RSS sampled after every chunk: growth
during the run +0.2 MB after the fix (+3.8 MB before — both
bounded; the difference is noise from the smaller startup
footprint). The pipeline decodes one chunk at a time, writes it
to a temp WAV, transcribes it and deletes it; the segments list
grows with words, not audio bytes. Temp chunk directories are
removed by the `TemporaryDirectory` context — the test asserts no
`geezflow-chunk-*` directory is left behind. No leak was found,
so no code was changed here; the bounded-memory behaviour is now
pinned by `test_long_audio_pipeline_memory_stays_bounded`
(growth < 30 MB over the run, total < 50 MB).

## 6. Bug fixes from earlier phases' limitation lists

* **(a) Phase 7 — programmatic `editor.undo()` bypassing the
  autocorrect-undo suppression: FIXED.** The suppression now
  lives in the undo path itself: the editor widget is
  `_EditorTextEdit(QPlainTextEdit)` in `ui/editor_page.py`, whose
  `undo()`/`redo()` set `_suppress_autocorrect_once` before
  calling the base implementation — so toolbar, keyboard and
  programmatic undo are all covered. (Qt's own Ctrl+Z handling
  calls the C++ slot directly, so the event filter still sets the
  flag for key presses too.) Tested: autocorrect on, type
  `teh ` → `the `, programmatic `editor.editor.undo()` →
  `teh `, and it stays `teh ` (no re-apply). Smoke check added.
* **(b) Voice-typing activity log recorded transcript text:
  FIXED** (found during the §7 audit). `_on_transcribed` logged
  the first line of the recognised text as the activity detail.
  It now logs only the model id and word count; the transcription
  record itself still keeps the text. Tested.
* **Not attempted** (per the brief): all Windows-only items —
  Keyman `.kmn` gaps, hotkey firing, tray visibility, registry —
  still need a Windows machine; they remain listed as unverified
  in their phase docs and in §9 below.
* **Not changed** (per the brief): the chunked-vs-whole model
  behaviour (Phase 6 documented it as a model property).

## 7. Privacy audit

**Method.** Grepped the whole codebase (`app/`, `database/`,
`engine/`, `ui/`) for network and telemetry identifiers and read
every `log_activity` call site (the app has no `logging`-module
use at all — it logs through `Database.log_activity` only).

**Network.** The only network call in GeezFlow's own code is
`urllib.request` in `engine/voice/model_store.py` — the
user-initiated model download (Download button → Hugging Face).
No `requests`, no `socket`, no `huggingface_hub` import anywhere
in our code. `faster-whisper` itself uses `huggingface-hub`
internally when a model is loaded by name / Hub id — that is
third-party code, it runs only when the user installs or loads a
model, and it is already documented in Phase 5. There is no other
network use: no update check, no license check, no crash upload.

**Telemetry/analytics.** None. No occurrence of `telemetry`,
`analytics`, `sentry`, `posthog`, `mixpanel`, `amplitude`,
`crashlytics`, `track_event`, `google-analytics` or `segment.io`
in the app's own code. Pinned by
`test_privacy_no_telemetry_or_network_in_app_code`, which scans
the source tree on every run.

**Logs.** `log_activity` details contain only event metadata:
document *titles* (user-chosen metadata, never body text),
filenames, model ids, chunk counts, setting keys/values, and
word counts. No document content, no transcript text, no audio.
The one exception found — voice typing logging the first line of
recognised text — was fixed in §6(b). Pinned by two tests: a
document save with a unique body string must leave no trace of
that string in the activity log, and a voice transcription must
leave no trace of the recognised words there (while the
transcription record itself keeps them).

**Data locations (unchanged).** Everything stays under the local
user-data folder (`%APPDATA%\GeezFlow` on Windows,
`~/.local/share/GeezFlow` on Linux): the SQLite database,
recordings under `recordings/`, models under `models/`,
transcription playback caches under the OS temp dir (deleted
with the page's temp directory). Nothing is uploaded anywhere.

**PRIVACY.md updated.** It now states the audit result: no
analytics/telemetry, no network except user-initiated model
downloads (plus the faster-whisper Hub use when loading a model),
and that activity logs record events only, never document or
transcript text.

## 8. Tests

* `pytest tests/` — **1,559 passed + 2 skipped** (1,543
  pre-existing + 16 new in `tests/test_performance_phase8.py`).
  New coverage:
  * Startup (fresh subprocess): heavy modules absent after app
    start; import+create < 5 s (measured ~0.52–0.62 s);
    idle RSS < 300 MB (measured ~101 MB).
  * Low-memory helpers: defaults off; autosave floor 60 s;
    debounce 150/500 ms; playback cap 600 s / None.
  * Low-memory editor (live): Settings checkbox persists, counts
    debounce 150 → 500 → 150; autosave timer 5 s → 60 s in
    Low-memory mode.
  * Pipeline: default run unloads the engine; `keep_loaded`
    reuses it with no second load; `close()` unloads (and is
    idempotent).
  * Playback cache cap: 65 s file capped at 10 s decodes to
    ~10 s; uncapped to ~65 s; page duration 600 s for a 620 s
    project in Low-memory mode; cached engine evicted on refresh
    when the mode is on.
  * Large document: open < 2 s for the `setPlainText` call itself
    (the `processEvents()` drain after it gets a loose 15 s bound
    — it took 7.7 s once under full-suite load vs 0.05 s
    standalone, which is machine load, not the editor), recount
    < 0.5 s, keystroke < 0.25 s, save/autosave < 1 s on the 1 MB /
    10,000-paragraph doc; block-local word scan agrees with the
    old scan at the start, middle and end of a document.
  * Long audio: 10-minute pipeline, RSS growth < 30 MB over the
    run, no leftover chunk temp dirs.
  * Privacy: source scan for telemetry/network identifiers;
    document body absent from the activity log; recognised words
    absent from the voice activity log (but kept in the record).
  * Undo fix: programmatic `editor.undo()` suppresses the
    autocorrect re-apply.
* `python tests/smoke_run.py` — **138/138** (was 131; +7 Phase 8
  checks: no heavy library at startup, low-memory default off,
  low-memory toggle persists + debounce follows, low-memory off
  restores the fast debounce, playback-cache cap truncates, and
  the autocorrect undo check now also covers the programmatic
  path with a repeat-correction check).
* All headless (`QT_QPA_PLATFORM=offscreen`). No Windows run yet.

## 9. Dependencies

None added. `requirements.txt` unchanged (still
PySide6-Essentials 6.12.1, pytest 9.2.0, python-docx 1.1.0,
faster-whisper 1.2.1, sounddevice 0.5.2, numpy 2.3.4, av 18.1.1
— all pinned, minimal). The lazy-import work uses stdlib only
(`TYPE_CHECKING` + local imports).

## 10. Files

Created:

* `tests/test_performance_phase8.py` — 16 tests.
* `docs/phase8.md` — this file.

Modified:

* `app/configuration.py` — `low_memory_mode` default + Low-memory
  constants and helpers (`is_low_memory`,
  `effective_autosave_interval_seconds`, `count_debounce_ms`,
  `playback_cache_max_seconds`).
* `engine/voice/audio.py`, `engine/voice/recorder.py`,
  `engine/transcription/audio_import.py` — numpy imported lazily
  (typing-only at module level, local import in each function
  that touches samples). No behaviour change.
* `ui/voice_typing.py` — microphone enumeration deferred from
  `__init__` to `refresh()` (sounddevice no longer loads at
  startup); activity log no longer records transcript text (§6b).
* `ui/editor_page.py` — `_EditorTextEdit` (undo/redo suppression
  in the undo path); block-local `_current_word_range`;
  tail-only `_maybe_autocorrect`; span-only
  `_pending_display_intact`; counts debounce + autosave floor
  read the Low-memory helpers.
* `engine/transcription/pipeline.py` — `keep_loaded` + `close()`
  + load-skipping reuse (`_engine_matches`); engine exposed as
  `self.engine`.
* `engine/transcription/audio_import.py` — `decode_to_wav(...,
  max_seconds=...)` cap (WAV windowed path + PyAV frame budget).
* `ui/transcription.py` — cached-engine reuse in normal mode,
  eviction in Low-memory mode (`refresh()` + run-finished),
  playback cache capped via `playback_cache_max_seconds`,
  player duration capped the same way; `_TranscribeWorker`
  gains `keep_loaded` and exposes its transcriber.
* `ui/settings_page.py` + `ui/i18n.py` — Low-memory mode
  checkbox + hint (EN + AM first-pass).
* `ui/main_window.py` — `low_memory_mode` setting applies live
  (editor / script writer / transcription refresh).
* `tests/smoke_run.py` — 5 new Phase 8 checks (131 → 136).
* `PRIVACY.md` — audit result (§7).
* `docs/build-progress.md`, `README.md` — Phase 8 entries.

Not changed: `requirements.txt` (no new dependencies),
`engine/keyboard/`, `engine/windows/`, `keyboard_layouts/`,
`engine/dictionary/` (except through the editor fix above),
`engine/voice/asr.py` (its lazy faster-whisper import was
already correct).

## 11. Known limitations

* **Not run on Windows yet** (same as Phases 1–7). All numbers in
  §1 are Linux measurements on this VM; Windows startup time,
  memory and typing latency are unverified and will differ (Qt
  backend, PortAudio bundling, disk speed).
* The 5 s startup bound and 300 MB idle-RSS bound in the test are
  deliberately loose — they guard against regressions, not
  against 100 ms of noise.
* Low-memory mode caps *playback* at 10 minutes; it does not
  cap transcription length (the chunked pipeline is already
  bounded) and does not shrink the model itself (~40 MB–486 MB
  on disk, ~1–2 GB RAM while loaded, per Phase 5).
* In Low-memory mode a Resume / second transcription run pays a
  full model load each time — that is the point of the mode, but
  it makes repeat runs slower.
* The 512-character scan window in the editor means a single
  word longer than 512 characters is not offered as a suggestion
  and is not autocorrected — pathological input only.
* DOCX export of very long documents is slow (§4.1) — one-off
  action, left for a later phase.
* Windows-only items from Phases 4–7 remain unverified: Keyman
  `.kmn` gaps, hotkey firing, tray visibility, registry writes,
  microphone capture, model download/install, playback on a real
  output device.
