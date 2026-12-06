# Phase 6 — Long-form audio transcription (2026-12-05)

**Status: DONE on Linux, verified headlessly. Nothing in this phase
has run on Windows yet — every Windows-only behaviour below is
marked UNVERIFIED.**

Phase 1–5's 1,440 tests (+ 2 skipped) still pass; Phase 6 adds 64 new
tests (1,504 passed + 2 skipped total), and the smoke runner grows
from 93 to 106 checks, all passing.

## 1. The ffmpeg decision (evaluated honestly, then picked)

Phase 5 ended WAV-only because pip resolves PyAV to 19.x, whose
`av.open()` rejects the `metadata_errors` keyword faster-whisper
1.2.1 passes. Four options were evaluated on this machine:

| Option | Headless result here | Windows installer (Phase 9) | Verdict |
|---|---|---|---|
| **(a) Pin PyAV < 19** (`av==18.1.1`) | **Works.** `av.open(path, metadata_errors="ignore")` accepted; MP3/M4A/FLAC/OGG all decode to the right duration (~7.88 s) and sample count. Also repairs faster-whisper 1.2.1's own path-based `transcribe()` (verified: it now decodes an MP3 directly). | **Packable.** Wheels exist for Windows (cp311-abi3, works on 3.12) and Linux; no system ffmpeg needed. | **PICKED.** |
| (b) imageio-ffmpeg (static ffmpeg binary) | Works. Its ffmpeg 7.0.2 binary decoded MP3/M4A/FLAC/OGG correctly. | Packable (the binary ships in the wheel, PyInstaller collects it as data) — but the Windows binary is **~87 MB** (vs av's ~29 MB wheel). | Rejected: 87 MB + subprocess management for no gain over (a). |
| (c) static-ffmpeg | Not tested beyond reading its docs: it downloads a binary at first run, which needs network at runtime — worse than (b) for an offline-first app. | Needs a download step inside the installer. | Rejected without a live test; strictly worse than (b). |
| (d) System ffmpeg | Works here (system ffmpeg 8.1.2 is installed) — but proves nothing about the target machine. | **Not packable.** Stock Windows has no ffmpeg; the installer would have to bundle or download one, which is just (b) done badly. | Rejected as a requirement. |

**Why (a) is safe, not just convenient:** `av` is already a
transitive dependency of faster-whisper — pinning it adds no new
binary to the installer (the 18.1.1 Windows wheel is ~29 MB, and
faster-whisper was already shipping an av wheel). faster-whisper
1.2.1 requires only `av>=11` (no upper bound), so `av==18.1.1`
satisfies it. GeezFlow decodes to numpy itself through PyAV's
stable API (`open` / `decode` / `AudioResampler`), exactly like it
already decoded WAV through the stdlib — faster-whisper never
needs its own file decoding, though that path now works too as a
side effect. **Trade-off, stated plainly:** pinning a transitive
dependency is a bet that a future faster-whisper won't require
`av>=19`. If it does, the pin must be revisited (and the PyAV 19
incompatibility re-checked — it may be fixed upstream by then).
The pin is in `requirements.txt` with this reasoning in its comment.

**Formats verified with real files** (all from the same FLEURS
Amharic clip, `tests/fixtures/`): WAV, MP3, M4A (AAC), FLAC, OGG
(Opus) — each probed (duration 7.88 s) and decoded to 16 kHz mono
in tests. Anything else FFmpeg/PyAV supports (AAC, WMA, AIFF,
WebM audio, …) is *accepted by the suffix list* but **not verified
with a real file** — the probe will fail loudly on a file PyAV
cannot actually decode, and no format is claimed to work until a
real file of that format has been imported in a test. A renamed
`.txt` and an unknown suffix (`.xyz`) both produce clear errors
in tests.

## 2. Architecture

```
ui/transcription.py         TranscriptionPage (import, run, edit, export)
engine/transcription/audio_import.py   probe/decode (PyAV 18 + stdlib WAV)
engine/transcription/chunker.py        plan_chunks + merge/dedup
engine/transcription/pipeline.py       ChunkedTranscriber (thread-safe, no Qt)
engine/transcription/project.py        TranscriptionProject + chunk states
engine/transcription/exports.py        TXT / DOCX / SRT / VTT / JSON (+ parsers)
engine/transcription/playback.py       AudioPlayer (sounddevice, streaming)
database/database.py        transcription_chunks table + project columns
```

Rules honoured (and how):

* **No model at startup.** The page never loads a model; the
  worker loads the active model when a run starts and unloads it
  in `finally`. The app starts with no model loaded.
* **Background transcription only.** `_TranscribeWorker` (QThread)
  runs the pipeline; chunk results arrive as Qt signals and the UI
  thread persists them. The UI never blocks on a model.
* **Bounded memory.** Each chunk is decoded on its own
  (`decode_audio(path, start, end)` — WAV via `wave.setpos`, other
  formats via PyAV seek + trim), written to a small temp WAV,
  transcribed, deleted. Only one chunk (~30 s, ~2 MB) is in RAM at
  a time — never the whole file. Playback likewise streams a temp
  WAV cache in 4,096-frame blocks.
* **No invented words.** The engine's segments are used verbatim,
  only offset by the chunk start. Silence decodes to an empty
  result; a failed chunk keeps its time range and error on record.
  User edits are stored in the segments themselves — there is no
  auto-correction anywhere in this phase.
* **No silently discarded work.** Chunk results are saved to the
  database the moment they finish; Cancel keeps finished chunks;
  a failed chunk is listed, never dropped.

## 3. Chunking math (why 30 s / 5 s)

* **Chunk length 30 s** — Whisper's native context window.
  faster-whisper already processes audio in 30 s windows
  internally, so a 30 s chunk is exactly one model window: nothing
  is wasted and nothing is silently re-chunked inside the backend.
* **Overlap 5 s** — about one or two sentences (~10–15 words) of
  shared context. Any word straddling a chunk boundary is fully
  inside at least one chunk, and the model sees the sentence around
  it in both chunks. Cost: 5/25 = 20% extra audio processed.
* **Step 25 s** (chunk − overlap). Chunk `i` covers
  `[i*25, i*25+30)`, clipped to the duration; the last chunk always
  ends exactly at the duration. `plan_chunks` + `check_coverage`
  prove there are no gaps (tested: 60 s → `[0,30),[25,55),[50,60)`;
  90 s → 4 chunks; a file shorter than 30 s is one chunk).

**Dedup rule.** The overlap is transcribed twice, so the same word
can come back as two segments with nearly identical timestamps.
The merge keeps exactly one copy per spoken word by *ownership
windows*: the timeline is partitioned at the midpoint of each
overlap (boundary `i` = `chunk[i+1].start + overlap/2` = 27.5 s,
52.5 s, … for the defaults). A segment is kept from the chunk whose
ownership window contains the segment's *midpoint*. Every
midpoint falls in exactly one window, so every segment is assigned
exactly once — no duplicates, and no segment is dropped for being
in two chunks at once. The merge returns segments sorted by start
time. Segments from a failed chunk are simply absent — the caller
records that chunk as failed instead of inventing text.

**Known edges of the rule (documented, not hidden):**

* If one chunk *misses* a word its neighbour caught, and the
  caught copy's midpoint falls in the missing chunk's window, that
  word is lost — the merge keeps the copy from the owning chunk
  and there is none. The 5 s overlap plus VAD makes a one-sided
  miss rare, but it is possible; see §5 for a real occurrence.
* A segment whose midpoint falls in a chunk that hasn't finished
  yet (e.g. after Cancel) is temporarily absent from the merged
  view even though its data is safe in the saved chunk row; it
  reappears when that chunk finishes.
* When the model returns *long* segments that span a boundary
  (one chunk returns one 8 s segment where its neighbour returned
  three ~2.5 s segments), the midpoint rule can keep both a long
  segment and a short one that overlap in time — a few words
  duplicated. Word-level timestamps would tighten this (Phase 7
  candidate, §6) but cannot fix the deeper issue in §5.

## 4. What works

* **Audio import** (`engine/transcription/audio_import.py`):
  `probe_audio` (duration/format/stream, no decoding),
  `decode_audio(path, start, end)` (one window at a time),
  `decode_to_wav` (streaming whole-file decode for the playback
  cache). WAV goes through the stdlib and never touches PyAV.
  Every failure is a specific error naming the file and the cause.
* **Chunked pipeline** (`pipeline.py`): progress callback
  (done/total after every chunk), Cancel (stops cleanly between
  chunks, keeps finished chunks), Pause (waits between chunks —
  the engine is never interrupted mid-chunk), retry-once-then-
  record-failed (with the chunk's time range in the error), resume
  from saved done-chunks. No Qt, no database connection — the UI
  wires callbacks to signals.
* **Transcription workspace** (`ui/transcription.py`, replaces the
  placeholder, wired into the sidebar + dashboard card): import
  via file picker or drag-drop; file info (name, duration,
  format); project list (reopen/resume/delete); Start / Resume /
  Pause / Cancel; progress bar + status; playback (play/pause/
  seek slider, click a segment to jump to that time); segments
  table (timestamps + editable text); full-transcript editor (one
  segment per line, Apply requires the line count to match the
  segment count — otherwise nothing changes, and the user is told
  why); search (find next) and replace-all across segments;
  export TXT/DOCX/SRT/VTT/JSON; Copy; Insert into document.
* **Projects** (`project.py` + `database.py`): one
  `transcriptions` row (title, source, duration, format,
  language, model, status, transcript text) + one
  `transcription_chunks` row per chunk (time range, status,
  segments JSON, error). New columns are added by migration to
  pre-Phase-6 databases (tested). The stored transcript text is
  always rebuilt from the merged segments, so text and segments
  can never disagree.
* **Exports** (`exports.py`): all five formats from the same
  segment list. SRT (`HH:MM:SS,mmm`) and VTT (`WEBVTT` header,
  `HH:MM:SS.mmm`) round-trip through the parsers in the same
  module (tests compare timings back); JSON is lossless; DOCX has
  one timestamped paragraph per segment (`[mm:ss] text`); TXT is
  plain text (the only format without timestamps, by design).
  A gap > 2 s between segments starts a new paragraph in TXT/DOCX.
* **Playback** (`playback.py`): `AudioPlayer` state machine
  (idle/playing/paused/ended, seek clamps to `[0, duration]`,
  clock-based position, end-of-file stops the stream cleanly).
  Plays the temp WAV cache through sounddevice; with no output
  device `play()` raises `PlaybackError` instead of pretending.
  The cache is ~32 KB/s on disk (1 hour ≈ 115 MB) and streams in
  256 ms blocks, so RAM stays flat.

## 5. Real-audio verification (2026-12-05, this machine)

Test clip: `tests/fixtures/amharic-fleurs-am001-x8.wav` — the
FLEURS Amharic clip repeated 8× with 0.5 s silence between
repetitions, 66.54 s, 3 chunks. Backend: stock Whisper tiny
(Systran, from cache), `language="am"`.

**Determinism first.** faster-whisper's default temperature list
(`[0.0, 0.2, …, 1.0]`) *samples*, so the same audio gives different
output on different runs — verified directly: chunk 0 returned 10
clean segments in one run and a single "tbōr tbōr …" segment in
the next, and chunk 1 returned 1 segment once and 0 the next time.
The real-backend check therefore uses a test-only engine wrapper
(`_DeterministicTinyEngine`, temperature=0.0, greedy) so runs are
repeatable. The product keeps the default sampling; the wrapper
lives only in the test file.

**Chunked vs whole-file (deterministic backend).** Whole-file:
16 segments, 64 words. Chunked: 18 segments, 67 words, status
`done`, 0 failed chunks, monotonic timestamps, no exact-duplicate
segments, first segment starts at 0.00 s, last ends at 66.54 s.
**Exact word equality does NOT hold — and the reason matters:**
the model transcribes the same audio differently depending on its
context window (whole file: "bae sfenzikim … porczukali nyalem";
chunks: "baas findigim … portugalingalem"). The model is a function
of window + preceding context, not of the audio alone, so no
chunking scheme can make chunked output word-identical to
whole-file output. The exact dedup proof therefore lives in the
test-double test (§7), where the engine returns identical segments
for the overlap and the merged transcript equals the 2 s grid over
the whole file exactly (34 segments, no duplicates, no losses).

Two real observations from the deterministic run, recorded here
because they bound what the pipeline can promise:

* **A few words duplicated at the 25 s boundary.** Chunk 2
  returned one 8 s segment (`25.02–33.02`) where chunk 1 returned
  three ~2.5 s segments, so the midpoint rule kept both the long
  segment and chunk 1's `25.16–27.80` — the opening words of
  repetition 4 appear twice. This is the long-segment edge in §3.
* **~2.5 s of speech not transcribed in either chunk.** Chunk 2's
  segments stop at 50.02 s although its audio runs to 55 s, and
  chunk 3's first segment starts at 52.74 s — repetition 7's
  opening ("Mennagir baas fendigim", 50.28–52.74 s) is missing from
  both. The audio in that window was verified present and correct
  (RMS 0.04–0.08 throughout; window decode correlates 0.99988
  with the whole-file decode). This is a **model miss, not a
  pipeline drop**: the pipeline returns exactly what the model
  produced and invents nothing for the gap. A failed chunk would
  be retried and recorded; a chunk the model returns empty for a
  stretch is indistinguishable from silence, so it cannot be
  detected as a failure. Users should know long transcriptions
  can have small gaps like this; the overlap only protects words
  the model actually returns.

**Format import (real files):** WAV/MP3/M4A/FLAC/OGG all probe to
7.88 s and decode to ~126,080 samples at 16 kHz (lossy codecs add
a little priming — M4A decodes 126,317). MP3 window decode
(2–4 s) returns ~32,000 samples.

## 6. What is missing / unverified

* **NOTHING in this phase has run on Windows.** In particular:
  importing MP3/M4A on a real Windows machine (PyAV 18.1.1 wheel),
  playback through a real Windows output device, and the whole
  workspace end to end are all UNVERIFIED. The user must test on
  his Windows laptop: import an MP3, transcribe it, play it back.
* **Exact whole-file equality is not achievable** with this model
  family (§5) — the pipeline guarantees no *pipeline-caused*
  duplication or loss (proven with the test double), not that the
  model agrees with itself across context windows.
* **Word-level dedup is not built.** `word_timestamps=True`
  would let the merge dedupe word by word and fix the
  long-segment duplication in §3, but it cannot fix the model's
  context-dependence, so it was left as a Phase 7 candidate
  rather than built on a false promise.
* **Formats beyond WAV/MP3/M4A/FLAC/OGG are unverified** with real
  files (§1) — accepted by suffix, will fail loudly if PyAV
  cannot decode them.
* **Playback position is clock-based**, not hardware-locked; it
  can drift a few tens of milliseconds under load. Fine for
  click-to-jump, not sample-accurate.
* **No live / streaming transcription** (unchanged from Phase 5);
  transcription still runs on a finished file, chunk by chunk.
* **No speaker labels, no auto-correction** (deliberate — faithful
  transcripts only; corrections, if ever added, must be separate
  and reversible).
* **The 87 MB imageio-ffmpeg alternative was rejected** (§1); if
  the PyAV pin ever becomes untenable, that is the fallback to
  re-evaluate.
* **Shook Tiny still needs its one-time conversion** (Phase 5);
  the long-form workspace uses whichever model is installed and
  active, and stock tiny's Amharic output is Latin
  transliteration, not Ethiopic script (Phase 5 §4) — the
  workspace does not change that.

## 7. Tests

* `pytest tests/` — **1,504 passed + 2 skipped** (1,440 + 2
  pre-existing; +64 new in `tests/test_transcription_phase6.py`).
  New coverage:
  * Import: probe + decode for WAV/MP3/M4A/FLAC/OGG (real
    fixtures), MP3 window decode, WAV window == whole-file
    decode (correlation > 0.999), streaming `decode_to_wav`,
    invalid file / unsupported suffix / missing file errors.
  * Chunking math: 1-chunk file, 60 s and 90 s plans, the
    66.54 s fixture (3 chunks, exact 5 s overlaps), invalid
    parameters, ownership boundaries at overlap midpoints,
    coverage check.
  * Merge/dedup (synthetic segments): identical overlap segments
    deduped to one copy, no-overlap content kept, sorting/
    monotonicity, failed chunk leaves a hole with no invented text.
  * Pipeline with the labelled test-double engine: chunked ==
    whole file exactly (34 segments on the 2 s grid); progress
    callback sequence; cancel keeps finished chunks (14 merged
    segments after cancelling mid-run — the (28,30) segment
    belongs to chunk 1's window, §3); resume skips done chunks
    (2 engine calls for 2 remaining chunks); failed chunk
    retried once then recorded with its time range; pause waits
    between chunks; silence → empty, not an error; missing file
    → pipeline failure.
  * Real backend (deterministic tiny, §5): structural check —
    done, 0 failed, monotonic, no exact duplicates, coverage,
    word count in the same range as whole-file.
  * Exports: TXT (paragraph gap), SRT/VTT round-trip with timing
    comparison, JSON round-trip, DOCX readable with timestamped
    paragraphs, empty-segment exports, unknown format rejected.
  * Playback: state machine (play/pause/seek/stop, position),
    seek clamping, callback drains to `ended` (finished notified
    once), no-output failure is an honest error, nothing-loaded
    error.
  * Projects: save/load round-trip (chunk states, failed chunk
    with error, transcript text == merged segments), plan
    rebuilt when chunk rows are missing, pre-Phase-6 database
    migration (columns + table added, old row intact).
  * Page (headless UI): import shows file info / rejects bad
    files, run completes and saves (4 segments, DB row + chunk
    row), cancel keeps finished chunks and Resume completes,
    segment edit + search/replace write back to the DB, Apply
    edits requires a matching line count, all five exports,
    segment click seeks playback, reopen-resume from the DB.
* `python tests/smoke_run.py` — **106/106** (was 93; +13 Phase 6
  checks: placeholder removed, real page, MP3 probe, chunk plan,
  dedup, import, real-backend chunked run, monotonicity, SRT
  round-trip, project save/load, playback state machine, honest
  no-output error, dashboard recents).
* All headless (`QT_QPA_PLATFORM=offscreen`). No Windows run yet.
* Fixtures added: `tests/fixtures/amharic-fleurs-am001.{mp3,m4a,
  flac,ogg}` (encoded from the FLEURS WAV with system ffmpeg) and
  `amharic-fleurs-am001-x8.wav` (8× clip + 0.5 s gaps, 66.54 s).

## 8. Dependencies

* `av==18.1.1` (new; BSD-3-Clause) — pinned, see §1. It was
  already a transitive dependency of faster-whisper; the pin makes
  it explicit and working. No other new dependency.
* `requirements.txt` stays pinned and minimal. No paid APIs, no
  new model downloads.

## 9. Files

Created:

* `engine/transcription/__init__.py` — package exports.
* `engine/transcription/audio_import.py` — probe/decode,
  `AudioInfo`, `AudioImportError` / `UnsupportedAudioError`.
* `engine/transcription/chunker.py` — `plan_chunks`,
  `merge_chunk_segments`, ownership boundaries, coverage check.
* `engine/transcription/pipeline.py` — `ChunkedTranscriber`.
* `engine/transcription/project.py` — `TranscriptionProject`,
  `ChunkState`.
* `engine/transcription/exports.py` — TXT/DOCX/SRT/VTT/JSON +
  SRT/VTT parsers.
* `engine/transcription/playback.py` — `AudioPlayer`.
* `ui/transcription.py` — TranscriptionPage.
* `tests/test_transcription_phase6.py` — 64 tests.
* `tests/fixtures/amharic-fleurs-am001.{mp3,m4a,flac,ogg}`,
  `tests/fixtures/amharic-fleurs-am001-x8.wav` — test fixtures.
* `docs/phase6.md` — this file.

Modified:

* `database/database.py` — `transcription_chunks` table, Phase 6
  columns on `transcriptions` (+ migration), project/chunk methods.
* `ui/main_window.py` — TranscriptionPage wired in (sidebar +
  dashboard card already pointed at `transcription`).
* `ui/placeholder.py` — `transcription` removed (it is real now).
* `ui/i18n.py` — dashboard empty-transcriptions string no longer
  says Phase 6 is coming (Amharic: only the stale second sentence
  removed, using words already in the string).
* `tests/smoke_run.py` — 13 new Phase 6 checks (93 → 106).
* `requirements.txt` — `av==18.1.1` (pinned, §1).
* `docs/build-progress.md`, `README.md`, `THIRD_PARTY_NOTICES.md`
  — Phase 6 entries.

Not changed: `engine/voice/` (the ASR engine's defaults are
untouched — the deterministic wrapper lives only in the test
file), `engine/keyboard/`, `engine/windows/`, `keyboard_layouts/`.

## 10. Known limitations (summary — see §6)

* Not run on Windows yet (import, playback, whole workspace).
* Chunked ≠ whole-file word-for-word with stock tiny (§5) — the
  model itself varies by context window; the pipeline's dedup is
  proven exactly with the test double.
* Long segments spanning a boundary can duplicate a few words;
  a model miss at a boundary can lose a few words (§5). Both are
  bounded to the boundary region by the 5 s overlap.
* Only WAV/MP3/M4A/FLAC/OGG verified with real files.
* Playback position is clock-based (small drift possible).
* No speaker labels, no auto-correction, no streaming.
