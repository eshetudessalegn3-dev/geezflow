# Phase 9 — Windows release packaging (2026-12-05)

**Status: DONE on Linux, verified as far as Linux allows. The
Windows installer itself has NOT been proven yet — Inno Setup is
Windows-only and there is no Wine on this machine, so the first
GitHub Actions run on `windows-latest` is the real validation
(§6 lists exactly what it must prove). Nothing in this phase
claims a Windows test that did not happen.**

Phase 1–8's 1,559 tests (+ 2 skipped) still pass; Phase 9 adds 26
new tests (1,585 passed + 2 skipped total), and the smoke runner
grows from 138 to 147 checks, all passing.

## 1. What was built

| Piece | File | What it does |
|---|---|---|
| Version source | `app/_version.py` | `__version__ = "0.1.0"` — the single source of truth. `app/configuration.py` re-exports it as `APP_VERSION`; the window title and the Settings footer display it; the spec reads it; the `.iss` `#define` must equal it (enforced by test). |
| Frozen paths | `app/paths.py` | `resource_path()` — stdlib only. Project root in development, `sys._MEIPASS` when frozen. Every shipped-data lookup goes through it. |
| PyInstaller spec | `geezflow.spec` | One-folder bundle `dist/GeezFlow/GeezFlow.exe`, windowed, version read from `app/_version.py`. |
| Inno Setup script | `installer/geezflow.iss` | Installs the PyInstaller folder to `{autopf}\GeezFlow`, desktop + Start Menu icons, uninstaller, "Run GeezFlow" after install. |
| Windows CI | `.github/workflows/build-windows.yml` | pytest → PyInstaller → Inno Setup → artifacts → GitHub Release on `v*` tags. |
| Fixture helper | `tests/fixtures/fetch_fixtures.py` | Fetches / derives / generates test audio (see §4). |
| Tests | `tests/test_packaging_phase9.py` | 26 tests: spec, version, `.iss`, workflows, fixtures, frozen paths, `.gitignore`. |

## 2. The frozen-path fix (found while writing the spec)

The spec was nearly wrong in a way that would have been
invisible. The app resolved its shipped data files with
`Path(__file__)` relative to the source tree:

* `engine/keyboard/engine.py` — `phonetic.json`
* `engine/voice/model_store.py` — `model_registry.json`
* `ui/main_window.py` — `ui/themes/*.qss`

In a PyInstaller bundle those `__file__` paths do not point at
the bundled data — and both failure modes are **silent**: a
missing `.qss` makes `apply_theme()` set an empty stylesheet
(no crash, just an unstyled app), and a missing `phonetic.json`
makes the keyboard engine fall back to its built-in mapping
(no crash, just the wrong source of truth).

Fix: `app/paths.py::resource_path()` returns the project-root
path in development and `sys._MEIPASS` when frozen, and all
three lookup sites now use it. `app/paths.py` is stdlib-only on
purpose — the keyboard engine is documented as UI-independent
(pure Python, no Qt imports), so the helper could not live in
`app/configuration.py` (which imports PySide6). No behaviour
changed in development: `resource_path()` returns exactly the
paths the old `__file__` code returned there (asserted by test).

Verified against the real bundle layout (§3): PyInstaller 6
puts the collected files under `dist/GeezFlow/_internal/`, and
a probe build proved `sys._MEIPASS` is exactly that directory
(`<bundle>/_internal`), so `resource_path()` resolves the data
files there. A simulated-frozen run (project Python,
`sys.frozen=True`, `_MEIPASS` pointed at the real bundle's
`_internal`) proved the dark theme applies, the engine loads the
real JSON (`used_fallback_layout is False`, `selam → ሰላም`), and
the registry loads 6 entries.

## 3. PyInstaller validation on Linux (what it proves, and what it does not)

A scratch venv (NOT in `requirements.txt`, deleted after the
build — see §7) with `requirements.txt` + `pyinstaller==6.22.3`
built the spec on this Linux machine:

```
pyinstaller geezflow.spec --noconfirm --clean
```

* **Build: SUCCEEDED.** `dist/GeezFlow/GeezFlow.exe` (11 MB) +
  `_internal/` libraries and data.
* **Bundle size: 495 MB** (Linux). Largest parts: `av.libs`
  101 MB, PySide6 100 MB, `ctranslate2.libs` 83 MB, onnxruntime
  35 MB. The scratch venv itself was 725 MB for comparison.
* **Frozen binary smoke: PASSED.** The binary ran offscreen for
  12 s (killed by timeout — it has no exit path on its own) with
  no traceback; the only stderr lines were the benign Qt locale
  note and the `systemTrayWindowChanged` warning that also
  appears in normal test runs. It wrote its startup row to the
  user database: `Application started / GeezFlow 0.1.0`.
* **Build warnings (Linux-only, recorded, not hidden):**
  PyInstaller could not resolve `libxcb-icccm.so.4`,
  `libxcb-render-util.so.0`, `libxcb-xkb.so.1` — X11 libraries
  this VM lacks. They affect only the xcb platform plugin;
  the offscreen run was unaffected. On Windows the Qt Windows
  platform plugin does not need them, so this is not expected
  to matter for the real build — but the first CI run must be
  watched for the equivalent warning class.

What this does **NOT** prove: anything about Windows. The Linux
binary is a different executable for a different OS. It proves
the spec's entry point, data files, hidden imports and frozen
path resolution are correct — which is the part of packaging
that can be validated here.

### Installer size expectations (honest)

The Linux bundle folder is 495 MB, and the Windows folder will
be in the same order (PySide6 + faster-whisper's CTranslate2 +
onnxruntime + PyAV dominate on every platform; the app code
itself is ~11 MB). Inno Setup's LZMA2 compression typically
roughly halves a bundle of native libraries, so a first guess
for `GeezFlowSetup.exe` is **~200–350 MB** — but that is an
estimate, not a measurement. The real number is whatever the
first CI run uploads; record it here when it lands. No model
is ever in the installer: models are downloaded by the user
in-app (§5 of phase5.md) and are not bundled.

## 4. Test fixtures vs the push (the constraint, and how it was solved)

The GitHub push goes through the connector's `push_files` tool,
which accepts UTF-8 files only and rejects the whole snapshot
on any non-UTF-8 content. The 6 binary audio fixtures in
`tests/fixtures/` therefore cannot live in the repo as committed
binaries. They are now `.gitignore`d (with `installer/output/`),
and the tests obtain audio three ways (`tests/fixtures/README.md`
documents all of this):

1. **Real speech — downloaded once, verified.** The FLEURS
   Amharic clip `am-001` is fetched from its stable,
   commit-pinned Hugging Face URL
   (`addisai/amharic-tts-benchmark`, resolve
   `1da11be640848bcf9b185be68ce52b815be1c865/audio/addis/am-001.wav`,
   `main` as fallback) and verified by size (695,060 bytes) +
   SHA-256 (`ca0fe591…e9fb7`) before use. The URL and checksum
   were verified on 2026-12-05: the downloaded bytes are
   byte-identical to the fixture Phases 5–6 used (SHA-256
   match, confirmed by direct download + hash).
2. **Derived fixtures — rebuilt from the base WAV.** The
   mp3/m4a/flac/ogg are encoded with the app's own PyAV stack
   (AAC needs float frames, Opus needs 48 kHz — the encoder is
   fed through a resampler; the first attempt without one failed
   on AAC and that failure is what the resampler fixes), and the
   x8 long clip is the base WAV repeated 8× with 0.5 s silence
   gaps via the stdlib `wave` module.
3. **Generated audio — no download at all.** Format-import,
   chunking, pipeline, playback and page tests use synthetic
   tone/silence WAVs written by the test itself. They never
   needed real Amharic speech; now they do not even touch the
   fixtures directory.

Tests that genuinely need real speech (the stock-tiny Amharic
detection test, the Shook Tiny tests, the real-backend
chunked-vs-whole structural test) call `ensure_base_wav()` /
`ensure_all_fixtures()` and `pytest.skip()` with a clear message
on `FixtureUnavailable` (offline + absent) — never a fake pass.
The smoke runner does the same, falling back to generated audio
for its structural checks and skipping only the real-backend
chunked run when offline.

### Proof the fetch path works (2026-12-05, this machine)

All 6 fixtures were moved aside (backed up, not deleted) and
the fixture-dependent suites re-run:

* `tests/test_transcription_phase6.py` + the real-backend
  Phase 5 clip test: **65 passed in 45 s** with the fixtures
  absent at start — the run re-downloaded the base WAV and
  re-derived the other five.
* After the run, the re-downloaded base WAV's SHA-256 matched
  the original exactly (`ca0fe591…e9fb7`), and the re-derived
  x8 clip's SHA-256 also matched the original exactly
  (`5744c534…2f91`, 5,868,872 bytes).
* The re-derived mp3/m4a/flac/ogg are **not** byte-identical to
  the old ffmpeg-encoded originals (e.g. mp3 126,894 bytes vs
  the old 63,310) — PyAV's encoder settings differ from
  ffmpeg's — but they pass the identical assertions (duration
  7.88 s ± 0.15, codec names, sample counts, RMS > 0.01), which
  is what the tests actually assert. The old files are not
  sacred; the assertions are.
* The offline path is covered by mocked tests
  (`test_fixture_skip_is_graceful_when_offline`,
  `test_fixture_download_rejects_bad_bytes`): a failed or
  corrupt download raises `FixtureUnavailable` and is refused,
  never used.

Local fixtures were NOT deleted: the originals are still on
disk here (restored by the fetch run itself). They are simply
no longer committed — a fresh clone gets them on first test run.

## 5. Inno Setup script

`installer/geezflow.iss` (Inno Setup 6, Windows-only):

* `AppName GeezFlow`, `AppVersion` from `#define MyAppVersion
  "0.1.0"` — must equal `app/_version.py` (test-enforced;
  Inno cannot read Python).
* `DefaultDirName {autopf}\GeezFlow`, `LicenseFile ..\LICENSE`,
  `AppPublisher GeezFlow Contributors`, `AppId` a generated
  GUID (`73CB0C27-5EB7-48B4-A70C-EC7E1ACA6FA8`).
* `[Files]` takes the whole PyInstaller folder
  (`..\dist\GeezFlow\*`) — the exact paths the CI workflow
  produces; the packaging test asserts every `Source` is one
  of those paths.
* Desktop icon (optional task, unchecked by default) + Start
  Menu icon, both using `GeezFlow.exe` itself as the icon
  (the repo has no `.ico` yet — `SetupIconFile` is deliberately
  omitted rather than invented).
* Uninstaller via the standard `{uninstallexe}` entry.
* `[Run]` offers "Run GeezFlow" after install
  (`postinstall skipifsilent`).
* Output: `installer/output/GeezFlowSetup.exe`
  (`OutputBaseFilename=GeezFlowSetup`).

The script was checked as far as headlessly possible: required
sections present, every `Source` refers to a CI-produced path,
no reference to a file that does not exist in the repo. Inno
Setup itself cannot run on Linux — the CI run is the real
validation (§6).

## 6. GitHub Actions Windows-build workflow

`.github/workflows/build-windows.yml`:

* Triggers: push to `main`, tags `v*`, manual `workflow_dispatch`.
* Job `build-windows` on `windows-latest`: checkout → Python
  3.12 → `pip install -r requirements.txt` → pytest (headless)
  → smoke → `pip install pyinstaller==6.22.3` (pinned; bump
  deliberately) → `pyinstaller geezflow.spec` → bundle-exists
  check → Chocolatey `innosetup --version 6.7.1` → `ISCC.exe
  installer\geezflow.iss` → installer-exists check → upload
  `GeezFlowSetup.exe` and the raw `dist/GeezFlow` folder as
  artifacts on every run → on `v*` tags, create a GitHub
  Release with the setup.exe attached
  (`softprops/action-gh-release@v2`, `contents: write`).
* **Why Chocolatey, not a pinned Inno Setup action:** Chocolatey
  is preinstalled on `windows-latest`, so this is one command
  with no extra third-party GitHub Action to trust, and the
  version is pinned (6.7.1 is a real Chocolatey package version
  for Inno Setup 6) so the compiler cannot drift. The script
  uses only long-stable Inno 6 directives. If Chocolatey ever
  drops 6.7.1, remove the `--version` flag to take the latest.
* `.github/workflows/ci.yml` was updated alongside: `apt-get
  update` before installing (the old script could fail on stale
  lists) and `libportaudio2` added next to `libegl1` (Phase 5
  noted the Linux PortAudio requirement; CI never had it).

### What the first CI run still has to prove (checklist)

1. `pip install -r requirements.txt` succeeds on
   `windows-latest` with Python 3.12 (notably: `av==18.1.1`
   ships a Windows wheel; `sounddevice` bundles PortAudio).
2. The full pytest suite passes on Windows (it has only ever
   run on Linux; the fixture fetch needs network egress to
   Hugging Face from the runner).
3. `pyinstaller geezflow.spec` succeeds on Windows and
   produces `dist\GeezFlow\GeezFlow.exe`.
4. `choco install innosetup --version 6.7.1` succeeds and
   `ISCC.exe` is at
   `%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe`.
5. The Inno compile succeeds and uploads
   `installer\output\GeezFlowSetup.exe` (record its real size
   in §3 above — the ~200–350 MB figure is an estimate).
6. The setup.exe installs on a real Windows 10/11 machine:
   app starts, dark theme applies, keyboard composes Amharic,
   no console window appears, uninstall removes it.
7. A `v*` tag creates the Release with the setup.exe attached.

Until items 1–6 are green, do not claim a Windows installer
works. Until item 7 is done, there is no public release.

## 7. Dependencies

* **Runtime: none added.** `requirements.txt` is unchanged
  (PySide6-Essentials 6.12.1, pytest 9.2.0, python-docx 1.1.0,
  av 18.1.1, faster-whisper 1.2.1, sounddevice 0.5.2,
  numpy 2.3.4 — all pinned, as before).
* **Build-only (NOT in requirements.txt):** PyInstaller
  6.22.3 (pinned in the workflow; the scratch venv used here
  installed exactly that version) and Inno Setup 6.7.1
  (pinned Chocolatey package in the workflow). Neither ships
  in the app.
* Scratch build artefacts used for validation
  (`~/workspace/.geezflow-scratch-venv`, 725 MB;
  `~/workspace/.geezflow-build`, 495 MB bundle) live outside
  the project and are deleted after this phase — they are not
  part of the repo and must not be pushed.

## 8. Tests

* `tests/test_packaging_phase9.py` — **26 new tests**, all
  passing: spec (entry, windowed, data files, hidden imports,
  excludes, version-from-source), version consistency
  (`app/_version.py` == `APP_VERSION` == `.iss` == window
  title / Settings label), `.iss` sections/keys/Sources,
  workflow YAML (triggers, `windows-latest`, required steps,
  pinned PyInstaller, tag-gated release), CI workflow still
  runs pytest + smoke, `requirements.txt` has no build tools,
  fixture download (mocked, verified, bad-bytes rejected,
  offline skip), generated audio for all formats, derived
  fixtures rebuilt, `resource_path()` frozen/unfrozen,
  `.gitignore` coverage (and that `geezflow.spec` is NOT ignored).
* `python tests/smoke_run.py` — **147/147** (was 138; +9
  Phase 9 checks: spec, windowed/hidden imports, bundled data,
  version agreement, `.iss` sections, title/Settings version,
  workflow parses, no build tools in requirements, fixture
  verifies).
* Rewired suites (fixture scheme): Phase 5 voice tests, Phase 6
  transcription tests (64), Phase 7 dictionary tests, Phase 8
  performance tests — see the full-suite result below.
* Full suite: **1,585 passed, 2 skipped in 3,760.89 s (1:02:40)**,
  run once at the end of this phase (EXIT=0) — exactly the Phase 8
  baseline (1,559 + 2 skipped) plus the 26 new Phase 9 tests, no
  regressions. Targeted suites during development: packaging +
  keyboard 662 passed; Phase 6 + real-backend clip test with
  fixtures moved aside 65 passed (fetch-path proof, §4); Phase 7
  + Phase 8 55 passed on clean re-run (one timing flake under
  load in an earlier combined run — see §9).

## 9. Known limitations

* **Nothing Windows has been proven.** The installer, the
  Windows bundle, the Inno compile, the Chocolatey pin, the
  `ISCC.exe` path, the Release step — all await the first CI
  run (§6). The Linux build validates the spec, not Windows.
* **Installer size is an estimate** (~200–350 MB) until CI
  uploads a real `GeezFlowSetup.exe`.
* **No `.ico` yet.** The installer and shortcuts use Inno's
  default icon / `GeezFlow.exe` as the icon. A branded icon
  is a future polish item, not a blocker.
* **No code signing.** The setup.exe is unsigned; Windows
  SmartScreen will warn on first install. Signing needs a
  certificate the project does not have — recorded, not faked.
* **The re-derived audio fixtures differ in bytes** from the old
  ffmpeg originals (mp3/m4a/flac/ogg only; base WAV and x8 are
  byte-identical). They pass identical assertions (§4).
* **VM slowness note:** after a VM restart mid-phase, the
  suite ran ~20× slower than before (Phase 7+8: 248 s vs
  seconds previously) and one Phase 8 test failed once in a
  combined run, then passed in isolation and passed on a clean
  re-run (55/55). That failure is recorded as a timing flake
  under load, not a regression: no Phase 9 change touches the
  undo/autocorrect path. The full-suite time on this VM is
  therefore not a meaningful benchmark.
* **Windows-only behaviours from Phases 4–8 remain unverified**
  (Keyman typing, hotkey, tray, registry, mic, MP3 import,
  playback on Windows) — Phase 9 changes none of them.

## 10. Files

Created:

* `app/_version.py` — single version source (`0.1.0`).
* `app/paths.py` — `resource_path()` (stdlib only).
* `geezflow.spec` — PyInstaller spec.
* `installer/geezflow.iss` — Inno Setup script.
* `.github/workflows/build-windows.yml` — Windows build + release.
* `tests/fixtures/fetch_fixtures.py` — fixture fetch/derive/generate.
* `tests/fixtures/README.md` — how fixtures are obtained.
* `tests/test_packaging_phase9.py` — 26 tests.
* `docs/phase9.md` — this file.

Modified:

* `app/__init__.py` — re-exports `__version__`.
* `app/configuration.py` — `APP_VERSION` from `app/_version.py`;
  re-exports `resource_path`.
* `app/application.py` — startup log now includes the version.
* `ui/main_window.py` — title shows the version; themes via
  `resource_path()`.
* `ui/settings_page.py` — version label in Settings (from the
  single source, never hard-coded).
* `engine/keyboard/engine.py` — layout path via `resource_path()`.
* `engine/voice/model_store.py` — registry path via `resource_path()`.
* `tests/test_voice_phase5.py` — real clip fetched on demand +
  skipped offline; resample test uses generated stereo tone.
* `tests/test_transcription_phase6.py` — generated audio for
  format/chunking/pipeline/playback/page tests; only the
  real-backend structural test uses the real clip (fetched,
  skipped offline).
* `tests/test_dictionary_phase7.py` — project fixture uses a
  generated tone WAV.
* `tests/smoke_run.py` — fixture fetch with generated-audio
  fallback + offline skip; +9 Phase 9 checks (138 → 147).
* `.github/workflows/ci.yml` — `apt-get update`, `libportaudio2`,
  fixture comment.
* `.gitignore` — binary fixture patterns + `installer/output/`.
* `installer/README.md` — how the installer is built, release steps.
* `README.md` — user install instructions (Releases download,
  double-click), Phase 9 status, phase table.
* `docs/build-progress.md` — Phase 9 entry.

Not changed: `requirements.txt` (no new runtime deps),
`engine/windows/` (Keyman generation stays a dev-time step from
source — the installed app does not regenerate the `.kmn`),
`models/` (no model bundled).
