# Test audio fixtures — how they are obtained

The binary audio files in this directory are **test-only** and are
**not committed to the repo**. They cannot be pushed through the
GitHub connector's `push_files` tool (UTF-8 files only), so they
are fetched or generated when the suite runs instead. The patterns
below are in `.gitignore`; this README and `fetch_fixtures.py`
are the only committed files here.

## The real Amharic clip (needed only by real-backend tests)

`amharic-fleurs-am001.wav` — the FLEURS Amharic clip `am-001`
(7.88 s, 44.1 kHz mono, 695,060 bytes) from the public dataset
[`addisai/amharic-tts-benchmark`](https://huggingface.co/datasets/addisai/amharic-tts-benchmark)
(reference text: መናገር ባያስፈልግም የሮማንስ ቋንቋን ካወቁ ፖርቹጋልኛ ለመማር ይቀልዎታል).

On first use, `fetch_fixtures.ensure_base_wav()` downloads it from
the commit-pinned URL

```
https://huggingface.co/datasets/addisai/amharic-tts-benchmark/resolve/1da11be640848bcf9b185be68ce52b815be1c865/audio/addis/am-001.wav
```

and verifies it (size 695,060 bytes + SHA-256
`ca0fe591f313b3347ee636cb93ba713ff0cb984c4f8da2d1bda8415076ce9fb7`)
before any test uses it. A present, verified file is reused and
nothing is downloaded. If the machine is offline and the file is
absent, the real-audio tests **skip with a clear message** — they
never fail and never fake audio.

To fetch it manually (e.g. before going offline):

```bash
python -c "from tests.fixtures.fetch_fixtures import ensure_all_fixtures; ensure_all_fixtures()"
```

## The other five fixtures (derived, never downloaded)

`amharic-fleurs-am001.{mp3,m4a,flac,ogg}` are encoded from the base
WAV with the app's own PyAV stack, and `amharic-fleurs-am001-x8.wav`
is the clip repeated 8× with 0.5 s silence gaps (66.54 s) built with
the stdlib `wave` module — see `fetch_fixtures.derive_derived_fixtures()`.
The derived x8 file is byte-size-identical to the original fixture
(5,868,872 bytes). They are rebuilt automatically when missing.

## Generated audio (most tests)

Format-import, chunking, pipeline, playback and page tests do NOT
need real Amharic speech. They use synthetic tone/silence WAVs
written by the test itself (`fetch_fixtures.write_tone_wav()` /
`generated_format_files()` / `generated_long_wav()`), so they run
fully offline with no download at all.

## What NOT to do

Do not commit `*.wav`, `*.mp3`, `*.m4a`, `*.flac` or `*.ogg` files
into this directory — the push will reject the whole snapshot.
Do not replace the real clip with synthetic audio in the
real-backend tests: stock tiny's Latin-transliteration behaviour
and Shook Tiny's Ethiopic output are only meaningful on real
Amharic speech.
