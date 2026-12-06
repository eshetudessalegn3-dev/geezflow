# Phase 5 — Voice typing + free local ASR (2026-12-05)

**Status: DONE on Linux, verified headlessly. Nothing in this phase
has run on Windows yet — every Windows-only behaviour below is
marked UNVERIFIED.**

Phase 1–4's 1,407 tests still pass; Phase 5 adds 35 new tests
(1,442 total), and the smoke runner grows from 81 to 93 checks,
all passing.

## 1. Model verification table

Every candidate was checked against its live Hugging Face page/API
on 2026-12-05 (license, size, format, runtime). File sizes below
are the exact byte counts from the Hugging Face API tree endpoint,
not estimates.

| Model | Source | License | Size | Format / runtime | RAM | Verdict |
|---|---|---|---|---|---|---|
| **Shook Tiny (Amharic)** `b1n1yam/shook-tiny-amharic-stage2-polish` | https://huggingface.co/b1n1yam/shook-tiny-amharic-stage2-polish | **Apache-2.0** (API tag; the card text itself states no license) | **152,969,688 B (~153 MB)** download (`model.safetensors` 151,061,672 B + tokenizer files); **~41 MB** after int8 CTranslate2 conversion | Transformers Whisper checkpoint → needs one-time `ct2-transformers-converter` step → faster-whisper | ~1 GB | **RECOMMENDED — integrated.** The only candidate verified to output real Ethiopic script on a real Amharic clip (§4). |
| **Whisper Tiny (stock, multilingual)** `Systran/faster-whisper-tiny` | https://huggingface.co/Systran/faster-whisper-tiny | **MIT** | **78,203,619 B (~78 MB)** (`model.bin` 75,538,270 B) | CTranslate2, ready for faster-whisper, no conversion | ~1 GB | **Offered.** Works immediately — but verified to output Latin transliteration, not Ethiopic script, on the Amharic test clip (§4). For Amharic text use Shook Tiny. |
| **Whisper Small (stock, multilingual)** `Systran/faster-whisper-small` | https://huggingface.co/Systran/faster-whisper-small | **MIT** | **486,212,372 B (~486 MB)** (`model.bin` 483,546,902 B) | CTranslate2, ready for faster-whisper, no conversion | ~2 GB | **Offered** (multilingual use). Verified to output Hebrew-script garbage, not Amharic, on the test clip (§4). Not an Amharic model. |
| **Shook Medium (Amharic)** `b1n1yam/shook-medium-amharic-2k` | https://huggingface.co/b1n1yam/shook-medium-amharic-2k | **NONE STATED** — the HF API record carries no license tag and no license in its card data; the card text states none | **3,055,550,401 B (~3.1 GB)**, 764M params | Transformers Whisper checkpoint → conversion needed | ~4 GB | **NOT OFFERED.** No license = no download from GeezFlow. Listed in the registry with the reason. Re-verify if the author adds a license. |
| **SaarAI Amharic-ASR-v3** `SaarAI/Amharic-ASR-v3` | https://huggingface.co/SaarAI/Amharic-ASR-v3 | **CC-BY-4.0** (card + API) | **3,139,359,726 B (~3.1 GB)**: 606M-param acoustic model + 613 MB KenLM 4-gram | w2v-bert-2.0 CTC + KenLM/pyctcdecode; needs transformers + torch + torchaudio + pyctcdecode + kenlm | ~4 GB | **NOT OFFERED — no backend.** It is not a Whisper model and cannot run in faster-whisper. Strongest published Amharic numbers of the candidates (authors: 24.42% avg WER over 9 test sets with LM, 25.44% without; weakest on narrowband 2G 40.6% and code-switching 37.9%; output is lowercased, no punctuation). Candidate for a later phase if a transformers backend is added. |
| **whisper-tiny-amharic-ct2 (unofficial)** `daswer123/whisper-tiny-amharic-ct2` | https://huggingface.co/daswer123/whisper-tiny-amharic-ct2 | **NONE STATED**, and no card text saying which checkpoint it was converted from | 75,538,345 B (~76 MB) | CTranslate2 | ~1 GB | **NOT OFFERED.** Unverifiable provenance. GeezFlow converts Shook Tiny from its official repo instead. |

### Reported Amharic performance — what the numbers actually mean

* **Shook Tiny card: 20.76% WER** on the author's own evaluation
  set. **Shook Medium card: 9.11% WER** on its own evaluation set.
  These two numbers are **not comparable** to each other or to
  anything else: different test sets, different (undisclosed)
  composition. The independent Addis AI benchmark (WAXAL natural
  speech, same Shook family, medium model) measured **35.0% WER**
  for Shook Whisper-medium — a reminder that a card's own-set WER
  is optimistic. **GeezFlow quotes no accuracy percentage anywhere
  in the product**; the only accuracy evidence is the single-clip
  test in §4, labelled as such.
* **SaarAI v3: 24.42% avg WER** (9 test sets, same pipeline, +LM)
  is the best *published, comparable* number of the candidates —
  but there is no backend for it in this phase, so it is not
  offered. Do not present it as GeezFlow's accuracy.
* **Stock Whisper tiny/small have no Amharic WER worth quoting**:
  both were verified here to not even output Ethiopic script on a
  real Amharic clip (§4). Their value in the app is multilingual
  fallback, not Amharic.

## 2. Architecture

```
ui/voice_typing.py      VoiceTypingPage (mic, record, transcribe, insert)
ui/model_manager.py     ModelManagerPage (download/install/select/remove)
engine/voice/asr.py     ASREngine interface + FasterWhisperEngine (real)
engine/voice/recorder.py Recorder state machine + SoundDeviceCapture
engine/voice/audio.py   WAV decode/encode, 16 kHz mono, RMS level
engine/voice/model_store.py  registry + download (resumable) / install / remove
engine/voice/convert.py    one-time Whisper -> CTranslate2 conversion
models/model_registry.json  verified catalogue (6 entries, 3 offered)
database/database.py    create_transcription() / get_transcription() (new)
```

Rules honoured (and how):

* **No model at startup.** `FasterWhisperEngine` imports
  `faster_whisper` lazily inside `load()`; the voice page loads the
  active model only when transcription starts and unloads it in the
  worker's `finally`. The app starts with no model loaded.
* **Background transcription only.** `_TranscribeWorker` (QThread)
  loads, transcribes, unloads. The UI never blocks on a model.
* **Finalised segments only.** The worker yields
  `engine.transcribe_segments()` results and the page appends each
  segment as it arrives. A segment is complete when yielded — it is
  never revised, and no unstable partial is ever inserted.
* **No downloads without the user pressing Download.** The model
  manager's Download button is the only trigger; downloads go to
  the user-data models folder (`%APPDATA%\GeezFlow\models`),
  never next to the program. Nothing is bundled in the installer.
* **No faked recognition.** There is no fake engine in the product.
  The only test-double engine lives in `tests/test_voice_phase5.py`,
  is named as a test double, and is used solely for pipeline tests.
* **Recordings preserved.** On Stop the WAV is written to
  `recordings/voice-YYYYMMDD-HHMMSS.wav` under user data *before*
  transcription starts. Cancel (before Stop) discards — nothing was
  written yet. A failed transcription keeps the file, shows its
  path, and offers Retry on the same file.
* **Silence is empty, not invented.** Transcription runs with
  Silero VAD filtering (`vad_filter=True`). Verified in §4: without
  VAD the same model hallucinated repeated Amharic words on
  silence; with VAD it returns empty text.

## 3. The Shook Tiny conversion (why, and the exact step)

faster-whisper loads CTranslate2 directories (`model.bin` +
`config.json` + tokenizer files). Shook Tiny ships as a
Transformers checkpoint (`model.safetensors` + slow-tokenizer
files, **no `model.bin`, no `tokenizer.json`**). Loading the raw
repo fails with `RuntimeError: Unable to open file 'model.bin'` —
verified on this machine — and the backend reports that plainly
instead of misreading it.

The conversion uses the official tool and needs `transformers` +
`torch`, which are deliberately **not** GeezFlow runtime
dependencies (torch CPU alone is ~800 MB). It is a one-time,
user-approved setup step, run once per model:

```bash
pip install "transformers[torch]" ctranslate2
ct2-transformers-converter --model b1n1yam/shook-tiny-amharic-stage2-polish \
    --output_dir shook-tiny-ct2 --quantization int8 \
    --copy_files preprocessor_config.json
```

Notes: `tokenizer.json` is **not** copied — the repo has none, and
the converter generates the vocabulary files itself. The result
on this machine was a 40,520,007-byte `model.bin` (+ `config.json`,
`preprocessor_config.json`, `vocabulary.json`) that faster-whisper
loads directly. In the app, the model manager's Install button
runs this conversion (via `engine/voice/convert.py`) when the
tools are present, and otherwise shows the exact setup command
above and leaves the model at status `downloaded` — never
half-installed. `downloaded` vs `installed` is a real, visible
distinction in the UI for exactly this reason.

## 4. Real-audio verification (2026-12-05, this machine)

Test clip: `tests/fixtures/amharic-fleurs-am001.wav` — 7.88 s,
44.1 kHz mono, 695,060 bytes, from the
`addisai/amharic-tts-benchmark` dataset (FLEURS Amharic audio,
clip `am-001`). Reference text as published in that dataset's
table:

> መናገር ባያስፈልግም የሮማንስ ቋንቋን ካወቁ ፖርቹጋልኛ ለመማር ይቀልዎታል

The fixture is test-only (not shipped in the installer). All runs
below used CPU int8, `language="am"`, on this 4-vCPU VM.

| Model | Raw output (verbatim) | Time |
|---|---|---|
| **Shook Tiny** (converted int8, §3) | መናገር ባያስፈንዝግም የሮማንስ ቋንቋን ካወቁ ፖርቹጋለኛ ለመማር ይቀንሎታል | 1.7 s |
| **Shook Tiny + VAD** | identical to above | — |
| Whisper Tiny (stock, Systran) | ` Mennagir baas frindigim Yeroman squangguan kauboku Portugalingailema Marikanlothan` (Latin transliteration; language detected as `am`, prob 1.0) | 1.0 s |
| Whisper Small (stock, Systran) | `מננגר, ביאספנדגים ירומנס קו-קו-קו-קו פורטוגליניה למה מריקן לדען` (Hebrew-script output) | 0.2 s (as measured) |

Shook Tiny on this **single clip**: 5 of 8 words exactly right;
3 words differ by 1–2 letters (ባያስፈንዝግም / ፖርቹጋለኛ /
ይቀንሎታል). That is 3/8 word errors on one clip — reported here
as a single-clip observation, **not** a benchmark and **not** an
accuracy claim. One clip cannot support a WER.

Silence test (2 s of digital silence, generated):

| Model | Without VAD | With VAD (`vad_filter=True`, the app default) |
|---|---|---|
| Shook Tiny | `አይደለም አይደለም አይደለም አይደለም` (hallucinated) | **empty** — correct |
| Whisper Tiny | empty | empty |

The silence hallucination is why VAD filtering is the default
and why the smoke test asserts empty output for silence.

Also verified during development: `WhisperModel("tiny")` loads
in ~1.7 s from cache; the full test suite's real-backend tests
(`tests/test_voice_phase5.py`) cover silence, the Amharic clip
with stock tiny, and — when `GEEZFLOW_SHOOK_CT2_DIR` points at a
converted directory — the Shook Tiny clip + silence tests. Without
that variable the Shook tests skip with a clear reason.

## 5. What works

* **Voice Typing page** (`voice_typing` sidebar item, replaces the
  placeholder): microphone selector listing real input devices,
  Test microphone with a live level meter, big mic button,
  recording status + elapsed timer, live level bar, language
  (Amharic/English) + model selectors, editable recognised-text
  area, Pause / Resume / Stop & transcribe / Cancel /
  Retry / Insert into document / Copy. Pause really pauses
  capture (frames dropped while paused — unit-tested). Stop
  writes the WAV, then transcribes in the background. Cancel
  discards. Insert puts the text into the Quick Typing editor at
  the cursor. Copy uses the system clipboard.
* **Model manager** (`ai_models` sidebar item, replaces the
  placeholder): all 6 registry entries with name, size, license,
  status and quality notes; Download (progress bar, resumable via
  HTTP Range, interruptible with the partial file kept),
  Install (copy for CTranslate2 models; conversion for Shook Tiny,
  with the honest missing-tools message), Select (active model),
  Remove (with confirmation), full detail view. Not-offered models
  are shown greyed out with the reason and cannot be downloaded.
* **ASR backend**: `FasterWhisperEngine` (faster-whisper 1.2.1,
  CTranslate2, CPU int8) behind the `ASREngine` interface
  (`load` / `transcribe` / `transcribe_segments` / `unload` /
  `is_available`). Accepts local CTranslate2 directories and
  faster-whisper model names / CT2 Hub ids (auto-download).
* **History**: voice results are saved to the `transcriptions`
  table (`create_transcription`/`get_transcription` added) and
  appear in dashboard recents and (via the activity log) on the
  History page.
* **Recording state machine**: `Recorder` (idle/recording/paused/
  stopped, cancel-discards) is pure Python, no Qt, no hardware —
  fully unit-tested including pause-then-stop and elapsed-time
  excluding pauses.

## 6. What is missing / unverified

* **NOTHING in this phase has run on Windows.** In particular:
  microphone capture via sounddevice, the tray "Voice Typing"
  menu item landing on the new page on a real machine, and model
  download/install on a real Windows machine are all UNVERIFIED.
  The user must test on his Windows laptop: plug in / enable a
  microphone, download Shook Tiny from the model manager, run the
  one-time conversion (or use stock tiny first), record and check
  the text.
* **Shook Tiny is not one-click installable yet.** Download works
  from the manager, but Install needs `transformers` + `torch`
  installed once (the exact commands are shown in the app and in
  §3). A future phase could ship a pre-converted CTranslate2
  directory from a trusted location, or vendor a torch-free
  converter — neither exists today. Until then, stock Whisper
  Tiny/Small install in one click but do not write Amharic script.
* **Only WAV input is supported.** faster-whisper 1.2.1 decodes
  files through PyAV, but pip currently resolves PyAV to 19.x,
  whose `av.open()` rejects the `metadata_errors` keyword
  faster-whisper passes — path-based `transcribe()` raises
  `TypeError` on this stack (reproduced). GeezFlow therefore
  decodes WAV itself (stdlib + numpy) and passes float arrays.
  MP3/M4A/etc. raise a clear "only WAV" error. Phase 6 needs a
  pinned PyAV (<19) or ffmpeg for long-form files.
* **No streaming / live partial text.** Transcription runs on the
  finished recording (Stop → transcribe whole file, segments
  appended as finalised). True live dictation (transcribe while
  speaking) is not built; faster-whisper is not a streaming
  engine, and Addis Scribe Streaming (the native-streaming
  alternative) is a 13.9 GB NeMo repo — out of scope here.
* **Downloads track Hugging Face `main`.** Registry URLs are
  `resolve/main/...` (not pinned to a commit SHA). A model author
  could replace the files under the same URL; pinning SHAs is a
  small hardening step for a later phase.
* **No microphone on this build machine.** `list_input_devices()`
  returns `[]` here (verified — no fake device). The no-mic error
  path is tested for real; actual recording with a real mic is
  Windows-only verification (above).
* **Linux PortAudio note:** on this VM `import sounddevice` failed
  until `libportaudio2` was installed (`OSError: PortAudio library
  not found`). The wheel bundles PortAudio on Windows/macOS, so
  no system install is needed there — still UNVERIFIED on Windows.
  The app degrades gracefully (no-mic state) when PortAudio is
  missing instead of crashing.
* **SaarAI v3 has no backend** (see §1). **Shook Medium has no
  license** (see §1). Both are listed, neither is offered.

## 7. User steps — download a model and try voice typing

1. Open GeezFlow → **AI Models** in the sidebar.
2. Select **Shook Tiny (Amharic)** (recommended) and press
   **Download**. (~153 MB. The progress bar shows MB downloaded;
   if the connection drops, press Download again — it resumes.)
3. Press **Install**.
   * If the conversion tools are installed, it converts (a few
     minutes) and the status becomes Installed.
   * If not, the page shows the one-time setup: install Python
     `transformers[torch]` + `ctranslate2` once (see §3), then
     press Install again. (Or, to try immediately with no setup,
     download **Whisper Tiny** instead — it installs in one click,
     but writes Latin transliteration, not Amharic script.)
4. Press **Select as active model**.
5. Open **Voice Typing**, pick your microphone, press **Test
   microphone** and speak — the level meter must move.
6. Press the big microphone button, speak Amharic, press
   **Stop & transcribe**. The text appears as it is recognised.
   Edit it, then **Insert into document** (goes to Quick Typing
   at the cursor) or **Copy**.
7. The result is saved to History automatically; the recording
   file is kept under your user-data `recordings/` folder.

## 8. Tests

* `pytest tests/` — **1,442 passed** (1,407 pre-existing + 35 new
  in `tests/test_voice_phase5.py`). New coverage:
  * Recorder state machine (start/pause/resume/stop/cancel,
    pause-then-stop, invalid transitions, elapsed excludes pauses).
  * Microphone enumeration with no device (real: `[]` on this VM)
    and with a broken PortAudio (graceful `[]`, no crash).
  * WAV round-trip + 44.1 kHz resample; non-PCM-16 rejection.
  * Registry verification (all entries have license-or-reason,
    size, source URL; offered models have download files).
  * Model store with a local HTTP server + a local test model
    file (NOT a real model): download, resume of a partial file,
    interrupt keeps partial, install/select/remove transitions,
    not-offered refusal, unknown-model refusal.
  * ASR interface shape; raw Transformers dir rejected with the
    `model.bin` message.
  * **Real backend, real audio**: silence → empty text (stock
    tiny, VAD); FLEURS Amharic clip → language `am`, non-empty
    text (stock tiny); Shook Tiny clip + silence (gated on
    `GEEZFLOW_SHOOK_CT2_DIR` — ran here, both passed).
  * Voice page pipeline with a test-double engine (labelled in
    the test file, never in the product) + fake capture stream:
    record/pause/resume/stop → text appears → row saved →
    dashboard recents show it; cancel discards (no file, no row);
    insert + copy; failure keeps the recording and Retry recovers
    it; mic-test level meter moves.
  * Model manager page: lists the registry, not-offered rows
    unselectable, download → install → select → remove end to end
    against the local test model; the real pages are real, not
    placeholders.
  * `create_transcription` round-trip.
* `python tests/smoke_run.py` — **93/93** (was 81; +12 Phase 5
  checks: registry loads, Shook Tiny offered / Medium not,
  voice + model pages real, no-model state, mic enumeration
  `[]`, recorder state machine, faster-whisper available,
  real-backend silence → empty, unload, transcription saved,
  dashboard recents).
* All headless (`QT_QPA_PLATFORM=offscreen`). No Windows run yet.
* Real-audio fixture: `tests/fixtures/amharic-fleurs-am001.wav`
  (FLEURS Amharic clip am-001, 695,060 bytes; source in §4).

## 9. Dependencies

* `faster-whisper==1.2.1` (new; MIT) — the ASR backend.
  Transitive: ctranslate2 (MIT), onnxruntime (MIT, VAD),
  tokenizers (Apache-2.0), huggingface-hub (Apache-2.0), av
  (BSD-3-Clause; see the §6 PyAV note — GeezFlow does not call
  it for WAV), plus small utilities.
* `sounddevice==0.5.2` (new; BSD-3-Clause) — microphone input.
* `numpy==2.3.4` (new; BSD-3-Clause) — audio buffers, resampling,
  RMS level. (The system Python had numpy 1.26.4; the project venv
  did not have numpy at all before this phase.)
* No other changes. `requirements.txt` stays pinned and minimal.
  `transformers` + `torch` are intentionally NOT added (one-time
  conversion tools only, §3).

## 10. Files

Created:

* `engine/voice/asr.py` — `ASREngine` interface,
  `FasterWhisperEngine`, `TranscriptionResult/Segment`, errors.
* `engine/voice/recorder.py` — `Recorder`, `SoundDeviceCapture`,
  `list_input_devices`, `InputDevice`.
* `engine/voice/audio.py` — WAV load/write, resample, RMS level.
* `engine/voice/model_store.py` — registry + download/install/
  select/remove, resumable downloads.
* `engine/voice/convert.py` — one-time Whisper→CTranslate2
  conversion helper.
* `ui/voice_typing.py` — Voice Typing workspace.
* `ui/model_manager.py` — AI Models (model manager) workspace.
* `tests/test_voice_phase5.py` — 35 tests.
* `tests/fixtures/amharic-fleurs-am001.wav` — real Amharic test
  clip (see §4).
* `docs/phase5.md` — this file.

Modified:

* `engine/voice/__init__.py` — exports for the voice package.
* `models/model_registry.json` — 6 verified entries (3 offered).
* `models/README.md` — Phase 5 layout (source/ vs ct2/).
* `database/database.py` — `create_transcription`,
  `get_transcription`.
* `ui/main_window.py` — voice typing + model manager pages wired
  in; `insert_voice_text()` (voice → editor at cursor).
* `ui/editor_page.py` — `insert_text_at_cursor()` (public).
* `ui/placeholder.py` — `voice_typing` / `ai_models` removed
  (they are real pages now).
* `tests/smoke_run.py` — 12 new Phase 5 checks (81 → 93).
* `requirements.txt` — faster-whisper, sounddevice, numpy (pinned).
* `docs/build-progress.md`, `README.md`, `THIRD_PARTY_NOTICES.md`
  — Phase 5 entries.

Not changed: `engine/keyboard/`, `engine/windows/`,
`keyboard_layouts/` (no engine or Keyman change).

## 11. Known limitations (summary — see §6)

* Not run on Windows yet (mic, download/install, tray voice item).
* Shook Tiny install needs the one-time conversion tools.
* WAV input only (PyAV 19 vs faster-whisper 1.2.1).
* No live/streaming dictation; transcription runs after Stop.
* Downloads track HF `main` (no commit-SHA pinning).
* No backend for SaarAI v3; no license for Shook Medium.
* Silence hallucination exists without VAD — VAD is the default
  and is load-bearing; do not turn it off.
