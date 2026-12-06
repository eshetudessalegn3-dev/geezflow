"""Phase 6 long-form transcription tests: audio import, chunking +
dedup, pipeline (cancel / retry / resume / pause), exports,
playback state machine, project save/recovery, transcription page.

Headless (QT_QPA_PLATFORM=offscreen).

Test doubles in this file only (labelled, never in the product):

* ``_TestDoubleChunkEngine`` — emits one segment per 2 s on a GLOBAL
  time grid, so the same spoken region returns identical segments
  from both neighbouring chunks. It proves the pipeline + merge
  (no duplicates, no losses) exactly. It does NOT recognise speech.
* ``_DeterministicTinyEngine`` — the REAL stock-tiny backend with
  ``temperature=0.0`` so runs are repeatable (faster-whisper's
  default temperature list samples, which makes repeated runs
  differ). Used only for the real-backend structural check; the
  product keeps its default sampling.

Real-backend note (see docs/phase6.md §5): exact word equality
between chunked and whole-file transcription does NOT hold with
stock tiny — the model transcribes the same audio differently
depending on its context window, so the real-backend test asserts
structural properties (monotonic, no exact duplicates, coverage)
and the exact dedup proof lives in the test-double test.
"""

import json
import re
import sqlite3
import threading
import time
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from database.database import Database
from engine.transcription import (
    AudioImportError,
    ChunkedTranscriber,
    TranscriptionProject,
    UnsupportedAudioError,
    decode_audio,
    decode_to_wav,
    export_docx,
    export_json,
    export_srt,
    export_transcript,
    export_txt,
    export_vtt,
    format_duration,
    merge_chunk_segments,
    parse_srt,
    parse_vtt,
    plan_chunks,
    check_coverage,
    probe_audio,
    segments_to_text,
)
from engine.transcription.audio_import import SUPPORTED_SUFFIXES
from engine.transcription.chunker import Chunk, ownership_boundaries
from engine.transcription.playback import AudioPlayer, PlaybackError
from engine.transcription.project import ChunkState
from engine.voice.asr import (
    ASREngine,
    FasterWhisperEngine,
    TranscriptionResult,
    TranscriptionSegment,
)
from engine.voice.audio import load_wav_mono_16k, write_wav
from tests.fixtures.fetch_fixtures import (
    BASE_WAV_DURATION_SECONDS,
    FixtureUnavailable,
    ensure_all_fixtures,
    generated_format_files,
    generated_long_wav,
)

# Phase 9 fixture scheme (see tests/fixtures/README.md): most tests
# use GENERATED audio (synthetic tone) — they never needed real
# Amharic speech. Only the real-backend structural test uses the
# real FLEURS clip, fetched on demand (and skipped when offline).
FIXTURES = Path(__file__).parent / "fixtures"
LONG_DURATION = 66.54  # generated long clip: same length/plan as the old x8


@pytest.fixture(scope="module")
def generated_formats(tmp_path_factory):
    """Tone WAV + mp3/m4a/flac/ogg encodings (generated, no download)."""
    return generated_format_files(tmp_path_factory.mktemp("generated-formats"))


@pytest.fixture(scope="module")
def long_generated(tmp_path_factory):
    """66.54 s tone WAV — same duration/chunk plan as the old x8 clip."""
    path = tmp_path_factory.mktemp("generated-long") / "long.wav"
    return generated_long_wav(path)


def _real_long_clip():
    """The real x8 FLEURS clip (fetched + derived if absent).

    Only the real-backend test needs it. Skips cleanly offline.
    """
    try:
        return ensure_all_fixtures()["amharic-fleurs-am001-x8.wav"]
    except FixtureUnavailable as exc:
        pytest.skip(f"real Amharic fixture unavailable: {exc}")


def _norm_words(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


# ---------------------------------------------------------------------------
# Test doubles (test file only — never in the product)
# ---------------------------------------------------------------------------

class _TestDoubleChunkEngine(ASREngine):
    """TEST DOUBLE. Emits one segment per 2 s on a GLOBAL time grid.

    The pipeline writes chunk wavs named ``chunk-{index}.wav``; the
    double reads the index and the default 30 s / 5 s step (25 s) to
    recover the chunk's absolute start, then emits segments at
    absolute times on the 2 s grid (0,2), (2,4), ... clipped to the
    chunk window. The same spoken region therefore returns
    byte-identical segments from both neighbouring chunks — exactly
    what the merge must dedupe. It does NOT recognise speech.
    """

    name = "test-double chunk engine (NOT A REAL BACKEND)"

    def __init__(self, fail_chunks=(), delay: float = 0.0):
        super().__init__()
        self.fail_chunks = set(fail_chunks)
        self.delay = delay
        self.calls = 0
        self.calls_per_chunk: dict[int, int] = {}

    @classmethod
    def is_available(cls):
        return True

    def load(self, model_path, model_id=""):
        self.model_id = model_id
        self._loaded = True

    def _chunk_start(self, wav_path) -> tuple[int, float]:
        name = Path(wav_path).stem  # chunk-{index}
        try:
            index = int(name.split("-")[1])
        except (IndexError, ValueError):
            return 0, 0.0
        return index, index * 25.0  # default step: 30 s chunk - 5 s overlap

    def transcribe_segments(self, wav_path, language="am"):
        self.calls += 1
        index, start = self._chunk_start(wav_path)
        self.calls_per_chunk[index] = self.calls_per_chunk.get(index, 0) + 1
        if index in self.fail_chunks:
            raise RuntimeError(f"test-double forced failure on chunk {index}")
        if self.delay:
            time.sleep(self.delay)
        audio = load_wav_mono_16k(wav_path)
        duration = len(audio) / 16000.0
        if len(audio) == 0 or float(np.sqrt(np.mean(audio ** 2))) < 1e-4:
            return  # silence: an honest empty result, like VAD-filtered ASR
        # Segments on the GLOBAL 2 s grid (0,2), (2,4), ... — the
        # first grid point at or after this chunk's absolute start.
        # Returned times are RELATIVE to the chunk wav (the pipeline
        # offsets them by the chunk start); the text names the
        # absolute start so the merged transcript is checkable.
        import math
        grid = math.ceil(start / 2.0) * 2.0
        t_abs = grid
        while t_abs < start + duration:
            end_abs = min(t_abs + 2.0, start + duration)
            yield TranscriptionSegment(
                start=t_abs - start, end=end_abs - start,
                text=f"w{int(t_abs)}")
            t_abs = end_abs

    def transcribe(self, wav_path, language="am"):
        segments = list(self.transcribe_segments(wav_path, language=language))
        return TranscriptionResult(
            text="".join(s.text for s in segments), segments=segments,
            language=language, model_id=self.model_id)

    def unload(self):
        self._loaded = False


class _DeterministicTinyEngine(FasterWhisperEngine):
    """TEST-ONLY wrapper around the REAL stock-tiny backend with
    temperature=0.0, so runs are repeatable. The product keeps
    faster-whisper's default temperature list (which samples and
    therefore varies run to run). Used only for the real-backend
    structural check."""

    name = "test-only deterministic tiny (REAL BACKEND, temperature=0)"

    def transcribe(self, wav_path, language="am"):
        audio = self._decode(wav_path)
        segments, info = self._model.transcribe(
            audio, language=language or None,
            vad_filter=self.vad_filter, temperature=0.0)
        seg_list = [TranscriptionSegment(float(s.start), float(s.end),
                                         str(s.text)) for s in segments]
        return TranscriptionResult(
            text="".join(s.text for s in seg_list), segments=seg_list,
            language=str(getattr(info, "language", "") or ""),
            language_probability=float(
                getattr(info, "language_probability", 0.0) or 0.0),
            duration=float(getattr(info, "duration", 0.0) or 0.0),
            model_id=self.model_id)

    def transcribe_segments(self, wav_path, language="am"):
        yield from self.transcribe(wav_path, language=language).segments


class _FakeOutputStream:
    """Fake sounddevice OutputStream: records start/stop; never plays."""

    def __init__(self, **kwargs):
        self.callback = kwargs.get("callback")
        self.started = False
        self.closed = False

    def start(self):
        self.started = True

    def stop(self):
        self.started = False

    def close(self):
        self.closed = True


# ---------------------------------------------------------------------------
# 1. Audio import
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("key,codec", [
    ("wav", "pcm"),
    ("mp3", "mp3"),
    ("m4a", "aac"),
    ("flac", "flac"),
    ("ogg", "opus"),
])
def test_import_probe_each_format(generated_formats, key, codec):
    # Generated tone audio: format import never needed real speech.
    path = generated_formats[key]
    info = probe_audio(path)
    assert info.format_name != ""
    assert info.codec.startswith(codec) or codec in info.codec
    assert abs(info.duration - 7.88) < 0.15, info
    assert info.sample_rate > 0 and info.channels >= 1


@pytest.mark.parametrize("key", ["wav", "mp3", "m4a", "flac", "ogg"])
def test_import_decode_each_format(generated_formats, key):
    # Generated tone audio: decoding never needed real speech.
    path = generated_formats[key]
    audio = decode_audio(path)
    assert audio.dtype == np.float32
    # ~7.88 s at 16 kHz; lossy codecs add a little priming/padding.
    assert 120_000 < len(audio) < 132_000, len(audio)
    assert float(np.sqrt(np.mean(audio ** 2))) > 0.01  # real signal, not silence


def test_import_decode_window_mp3(generated_formats):
    audio = decode_audio(generated_formats["mp3"], 2.0, 4.0)
    assert 30_000 < len(audio) < 34_000, len(audio)  # ~2 s at 16 kHz
    assert float(np.sqrt(np.mean(audio ** 2))) > 0.01


def test_import_decode_window_wav_matches_whole_file(generated_formats):
    wav = generated_formats["wav"]
    whole = decode_audio(wav)
    window = decode_audio(wav, 2.0, 4.0)
    expected = whole[2 * 16000:4 * 16000]
    assert len(window) == len(expected)
    # Same audio; the window resamples on its own grid, so allow a
    # small interpolation difference, but the correlation must be ~1.
    assert float(np.corrcoef(window, expected)[0, 1]) > 0.999


def test_import_decode_to_wav_streams(tmp_path, generated_formats):
    dest = tmp_path / "cache.wav"
    out = decode_to_wav(generated_formats["mp3"], dest)
    assert out == dest and dest.exists()
    audio = load_wav_mono_16k(dest)
    assert abs(len(audio) / 16000.0 - 7.88) < 0.15


def test_import_invalid_file(tmp_path):
    bad = tmp_path / "not-audio.mp3"
    bad.write_text("this is not an mp3", encoding="utf-8")
    with pytest.raises(AudioImportError):
        probe_audio(bad)
    with pytest.raises(AudioImportError):
        decode_audio(bad)


def test_import_unsupported_format(tmp_path):
    unknown = tmp_path / "file.xyz"
    unknown.write_bytes(b"\x00\x01\x02")
    with pytest.raises(UnsupportedAudioError) as excinfo:
        probe_audio(unknown)
    assert ".xyz" in str(excinfo.value)
    assert ".mp3" in str(excinfo.value)  # the supported list is named


def test_import_missing_file(tmp_path):
    with pytest.raises(AudioImportError):
        probe_audio(tmp_path / "gone.wav")


def test_import_supported_suffixes_cover_task_formats():
    for suffix in (".wav", ".mp3", ".m4a", ".flac"):
        assert suffix in SUPPORTED_SUFFIXES


# ---------------------------------------------------------------------------
# 2. Chunking math
# ---------------------------------------------------------------------------

def test_chunk_plan_short_file_is_one_chunk():
    chunks = plan_chunks(7.88)
    assert chunks == [Chunk(0, 0.0, 7.88)]
    assert check_coverage(chunks, 7.88) == []


def test_chunk_plan_60s():
    chunks = plan_chunks(60.0)
    assert [(c.start, c.end) for c in chunks] == [
        (0.0, 30.0), (25.0, 55.0), (50.0, 60.0)]
    assert check_coverage(chunks, 60.0) == []


def test_chunk_plan_90s():
    chunks = plan_chunks(90.0)
    assert [(c.start, c.end) for c in chunks] == [
        (0.0, 30.0), (25.0, 55.0), (50.0, 80.0), (75.0, 90.0)]
    assert check_coverage(chunks, 90.0) == []


def test_chunk_plan_long_fixture_is_three_chunks():
    chunks = plan_chunks(LONG_DURATION)
    assert len(chunks) == 3
    assert chunks[-1].end == pytest.approx(LONG_DURATION)
    assert check_coverage(chunks, LONG_DURATION) == []
    # Every join overlaps by exactly 5 s.
    for a, b in zip(chunks, chunks[1:]):
        assert a.end - b.start == pytest.approx(5.0)


def test_chunk_plan_invalid_params():
    with pytest.raises(ValueError):
        plan_chunks(0)
    with pytest.raises(ValueError):
        plan_chunks(60, chunk_seconds=5, overlap_seconds=5)
    with pytest.raises(ValueError):
        plan_chunks(60, chunk_seconds=30, overlap_seconds=-1)


def test_ownership_boundaries_are_overlap_midpoints():
    chunks = plan_chunks(90.0)
    assert ownership_boundaries(chunks, 5.0) == [27.5, 52.5, 77.5]


# ---------------------------------------------------------------------------
# 3. Merge / dedup (synthetic segments — exact)
# ---------------------------------------------------------------------------

def test_merge_dedupes_identical_overlap_segments():
    chunks = plan_chunks(60.0)
    # Both neighbours return the SAME segment for the overlap region.
    chunk0 = [TranscriptionSegment(0, 2, "a"), TranscriptionSegment(26, 28, "x")]
    chunk1 = [TranscriptionSegment(26, 28, "x"), TranscriptionSegment(30, 32, "b")]
    chunk2 = [TranscriptionSegment(52, 54, "c")]
    merged = merge_chunk_segments([chunk0, chunk1, chunk2], chunks, 5.0)
    texts = [(s.start, s.text) for s in merged]
    assert texts == [(0, "a"), (26, "x"), (30, "b"), (52, "c")]
    assert len([t for t in texts if t[1] == "x"]) == 1  # no duplicate


def test_merge_keeps_everything_when_no_overlap_content():
    chunks = plan_chunks(60.0)
    per_chunk = [
        [TranscriptionSegment(0, 2, "a")],
        [TranscriptionSegment(30, 32, "b")],
        [TranscriptionSegment(55, 58, "c")],
    ]
    merged = merge_chunk_segments(per_chunk, chunks, 5.0)
    assert [s.text for s in merged] == ["a", "b", "c"]


def test_merge_sorted_and_monotonic():
    chunks = plan_chunks(90.0)
    per_chunk = [
        [TranscriptionSegment(10, 12, "late"), TranscriptionSegment(0, 2, "early")],
        [TranscriptionSegment(40, 42, "mid")],
        [],
        [TranscriptionSegment(80, 82, "last")],
    ]
    merged = merge_chunk_segments(per_chunk, chunks, 5.0)
    starts = [s.start for s in merged]
    assert starts == sorted(starts)
    assert [s.text for s in merged] == ["early", "late", "mid", "last"]


def test_merge_failed_chunk_leaves_a_hole_not_invented_text():
    chunks = plan_chunks(60.0)
    merged = merge_chunk_segments(
        [[TranscriptionSegment(0, 2, "a")], [], [TranscriptionSegment(52, 54, "c")]],
        chunks, 5.0)
    assert [s.text for s in merged] == ["a", "c"]  # middle range: nothing


# ---------------------------------------------------------------------------
# 4. Pipeline with the test-double engine (exact dedup proof)
# ---------------------------------------------------------------------------

def test_pipeline_chunked_matches_whole_file_with_double(long_generated):
    """Exact dedup proof: the double returns identical segments for
    the overlap from both chunks, so the merged transcript must equal
    the 2 s grid over the whole file — same words, no duplicates,
    no losses."""
    engine_holder: dict = {}

    def factory():
        engine = _TestDoubleChunkEngine()
        engine_holder["engine"] = engine
        return engine

    tr = ChunkedTranscriber(long_generated, engine_factory=factory,
                            model_path="test-model", model_id="test")
    result = tr.run()
    assert result["status"] == "done"
    assert result["failed_chunks"] == []
    segments = result["segments"]
    # 2 s grid over 66.54 s: (0,2) ... (64,66), (66,66.54).
    assert len(segments) == 34, [(s.start, s.end) for s in segments]
    assert [s.text for s in segments] == [f"w{2 * i}" for i in range(33)] + ["w66"]
    starts = [s.start for s in segments]
    assert starts == sorted(starts)
    assert len(set(starts)) == len(starts)  # no duplicated segment
    assert segments[0].start == 0.0
    assert segments[-1].end == pytest.approx(LONG_DURATION)


def test_pipeline_progress_callback(long_generated):
    seen: list[tuple[int, int]] = []
    tr = ChunkedTranscriber(
        long_generated, engine_factory=_TestDoubleChunkEngine,
        model_path="test-model", model_id="test",
        progress_cb=lambda d, t: seen.append((d, t)))
    result = tr.run()
    assert result["status"] == "done"
    assert seen == [(1, 3), (2, 3), (3, 3)]


def test_pipeline_cancel_keeps_finished_chunks(long_generated):
    engine_holder: dict = {}

    def factory():
        engine = _TestDoubleChunkEngine(delay=0.3)
        engine_holder["engine"] = engine
        return engine

    stop = threading.Event()
    progress_seen: list[int] = []

    def progress(done, total):
        progress_seen.append(done)
        if done >= 1:
            stop.set()

    tr = ChunkedTranscriber(long_generated, engine_factory=factory,
                            model_path="test-model", model_id="test",
                            progress_cb=progress, stop_event=stop)
    result = tr.run()
    assert result["status"] == "cancelled"
    assert result["chunks"][0].status == "done"
    assert result["chunks"][1].status == "pending"
    assert result["chunks"][2].status == "pending"
    # Finished chunks are kept in the merged result: chunk 0's
    # segments up to its ownership boundary (27.5 s) — the (28,30)
    # segment belongs to chunk 1's window and appears once chunk 1
    # finishes (its data is safe in the saved chunk row meanwhile).
    assert len(result["segments"]) == 14
    assert result["segments"][0].text == "w0"


def test_pipeline_resume_skips_done_chunks(long_generated):
    # First run: cancel after chunk 0.
    stop = threading.Event()
    tr1 = ChunkedTranscriber(
        long_generated, engine_factory=_TestDoubleChunkEngine,
        model_path="test-model", model_id="test",
        progress_cb=lambda d, t: stop.set() if d >= 1 else None,
        stop_event=stop)
    first = tr1.run()
    assert first["status"] == "cancelled"
    # Second run: resume with the finished chunk's state.
    engine_holder: dict = {}

    def factory():
        engine = _TestDoubleChunkEngine()
        engine_holder["engine"] = engine
        return engine

    tr2 = ChunkedTranscriber(
        long_generated, engine_factory=factory,
        model_path="test-model", model_id="test",
        existing_states=first["chunks"])
    second = tr2.run()
    assert second["status"] == "done"
    # Only the 2 unfinished chunks were transcribed.
    assert engine_holder["engine"].calls == 2
    assert len(second["segments"]) == 34
    assert second["failed_chunks"] == []


def test_pipeline_failed_chunk_retries_once_then_is_recorded(long_generated):
    engine_holder: dict = {}

    def factory():
        engine = _TestDoubleChunkEngine(fail_chunks={1})
        engine_holder["engine"] = engine
        return engine

    failed_seen: list[ChunkState] = []
    tr = ChunkedTranscriber(
        long_generated, engine_factory=factory,
        model_path="test-model", model_id="test",
        chunk_done_cb=lambda s: failed_seen.append(s) if s.status == "failed" else None)
    result = tr.run()
    assert result["status"] == "done"  # the run completes around the failure
    assert len(result["failed_chunks"]) == 1
    failed = result["failed_chunks"][0]
    assert failed.index == 1
    assert failed.status == "failed"
    assert "25.0s" in failed.error and "55.0s" in failed.error  # time range kept
    assert "retry" in failed.error
    # Retried exactly once (2 calls for chunk 1).
    assert engine_holder["engine"].calls_per_chunk[1] == 2
    # The other chunks still finished, and no text was invented for
    # the failed chunk's ownership window [27.5, 52.5).
    assert result["chunks"][0].status == "done"
    assert result["chunks"][2].status == "done"
    assert all(not (27.5 <= (s.start + s.end) / 2 < 52.5)
               for s in result["segments"])  # by midpoint, as the merge assigns


def test_pipeline_pause_waits_between_chunks(long_generated):
    pause = threading.Event()
    pause.set()  # paused from the start
    progress_seen: list[int] = []
    done = threading.Event()
    result_holder: dict = {}

    def run():
        tr = ChunkedTranscriber(
            long_generated, engine_factory=_TestDoubleChunkEngine,
            model_path="test-model", model_id="test",
            progress_cb=lambda d, t: progress_seen.append(d),
            pause_event=pause)
        result_holder["result"] = tr.run()
        done.set()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    time.sleep(0.6)
    assert progress_seen == []  # nothing transcribed while paused
    assert not done.is_set()
    pause.clear()
    assert done.wait(timeout=10)
    assert result_holder["result"]["status"] == "done"
    assert progress_seen == [1, 2, 3]


def test_pipeline_empty_audio_window_is_empty_not_error(tmp_path):
    silence = tmp_path / "silence.wav"
    write_wav(silence, np.zeros(16000 * 3, dtype=np.float32))
    tr = ChunkedTranscriber(silence, engine_factory=_TestDoubleChunkEngine,
                            model_path="test-model", model_id="test")
    result = tr.run()
    assert result["status"] == "done"
    assert result["segments"] == []  # silence -> empty, honestly


def test_pipeline_missing_file_is_pipeline_failure(tmp_path):
    tr = ChunkedTranscriber(tmp_path / "gone.mp3",
                            engine_factory=_TestDoubleChunkEngine,
                            model_path="test-model", model_id="test")
    result = tr.run()
    assert result["status"] == "failed"
    assert result["error"] != ""


# ---------------------------------------------------------------------------
# 5. Real backend: chunked vs whole (deterministic temperature=0)
# ---------------------------------------------------------------------------

def test_real_backend_chunked_vs_whole_structural():
    """REAL BACKEND (stock tiny, temperature=0 for repeatability).

    Exact word equality does NOT hold — the model transcribes the
    same audio differently depending on its context window (whole
    file vs 30 s chunks), so this asserts the structural properties
    the pipeline owns: completion, monotonic timestamps, no exact
    duplicate segments, coverage of the file, and a word count in
    the same range as the whole-file run. The exact dedup proof is
    test_pipeline_chunked_matches_whole_file_with_double above.
    """
    long_clip = _real_long_clip()  # real Amharic speech; skips offline
    engine = _DeterministicTinyEngine()
    engine.load("tiny", model_id="whisper-tiny")
    try:
        whole = engine.transcribe(long_clip, language="am")
    finally:
        engine.unload()
    whole_words = _norm_words(whole.text)
    assert len(whole_words) > 0

    tr = ChunkedTranscriber(long_clip,
                            engine_factory=_DeterministicTinyEngine,
                            model_path="tiny", model_id="whisper-tiny",
                            language="am")
    result = tr.run()
    assert result["status"] == "done", result["error"]
    assert result["failed_chunks"] == []
    segments = result["segments"]
    assert len(segments) > 0
    starts = [s.start for s in segments]
    assert starts == sorted(starts)  # monotonic
    assert all(s.end >= s.start for s in segments)
    keys = [(s.start, s.end, s.text) for s in segments]
    assert len(set(keys)) == len(keys)  # no exact duplicate segment
    assert segments[0].start <= 1.0  # coverage: starts at the beginning
    assert segments[-1].end >= LONG_DURATION - 1.0  # ... ends at the end
    chunked_words = _norm_words(" ".join(s.text for s in segments))
    # Same order of magnitude as whole-file (the model itself varies
    # its wording by context; observed here: whole ~64, chunked ~67).
    assert 0.5 * len(whole_words) <= len(chunked_words) <= 1.5 * len(whole_words)


# ---------------------------------------------------------------------------
# 6. Exports
# ---------------------------------------------------------------------------

SEGMENTS = [
    TranscriptionSegment(0.0, 2.5, "ሰላም ዓለም"),
    TranscriptionSegment(3.0, 5.0, "እንደምን አለህ"),
    TranscriptionSegment(8.5, 10.0, "ደህና እደር"),
]


def test_export_txt_plain_text_no_timestamps(tmp_path):
    path = export_txt(SEGMENTS, tmp_path / "t.txt")
    text = path.read_text(encoding="utf-8")
    assert "ሰላም ዓለም" in text and "እንደምን አለህ" in text
    assert "00:" not in text
    # Gap 5.0 -> 8.5 s (> 2 s) starts a new paragraph.
    assert "\n\n" in text


def test_export_srt_round_trip(tmp_path):
    path = export_srt(SEGMENTS, tmp_path / "t.srt")
    text = path.read_text(encoding="utf-8")
    assert text.startswith("1\n00:00:00,000 --> 00:00:02,500\nሰላም ዓለም")
    parsed = parse_srt(text)
    assert len(parsed) == 3
    for original, back in zip(SEGMENTS, parsed):
        assert back.start == pytest.approx(original.start)
        assert back.end == pytest.approx(original.end)
        assert back.text == original.text


def test_export_vtt_round_trip(tmp_path):
    path = export_vtt(SEGMENTS, tmp_path / "t.vtt")
    text = path.read_text(encoding="utf-8")
    assert text.startswith("WEBVTT\n")
    assert "00:00:00.000 --> 00:00:02.500" in text
    parsed = parse_vtt(text)
    assert len(parsed) == 3
    for original, back in zip(SEGMENTS, parsed):
        assert back.start == pytest.approx(original.start)
        assert back.end == pytest.approx(original.end)
        assert back.text == original.text


def test_export_vtt_rejects_missing_header():
    with pytest.raises(ValueError):
        parse_vtt("00:00:00.000 --> 00:00:02.500\nhello\n")


def test_export_json_round_trip(tmp_path):
    path = export_json(SEGMENTS, tmp_path / "t.json", title="T",
                       source="a.mp3", language="am", model="tiny",
                       duration=10.0)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["title"] == "T" and data["language"] == "am"
    assert data["duration_seconds"] == 10.0
    assert data["segments"] == [
        {"start": 0.0, "end": 2.5, "text": "ሰላም ዓለም"},
        {"start": 3.0, "end": 5.0, "text": "እንደምን አለህ"},
        {"start": 8.5, "end": 10.0, "text": "ደህና እደር"},
    ]


def test_export_docx_readable_with_timestamps(tmp_path):
    path = export_docx(SEGMENTS, tmp_path / "t.docx", title="T")
    from docx import Document
    doc = Document(str(path))
    texts = [p.text for p in doc.paragraphs]
    assert texts[0] == "T"
    assert texts[1] == "[00:00] ሰላም ዓለም"
    assert texts[2] == "[00:03] እንደምን አለህ"


def test_export_empty_segments(tmp_path):
    assert export_txt([], tmp_path / "e.txt").read_text() == ""
    assert export_srt([], tmp_path / "e.srt").read_text() == ""
    vtt = export_vtt([], tmp_path / "e.vtt").read_text()
    assert vtt.startswith("WEBVTT")
    assert parse_vtt(vtt) == []
    data = json.loads(export_json([], tmp_path / "e.json").read_text())
    assert data["segments"] == []


def test_export_unknown_format(tmp_path):
    with pytest.raises(ValueError):
        export_transcript(SEGMENTS, "pdf", tmp_path / "t.pdf")


def test_segments_to_text_paragraph_gap():
    assert segments_to_text(SEGMENTS) == (
        "ሰላም ዓለም እንደምን አለህ\n\nደህና እደር")


def test_format_duration():
    assert format_duration(0) == "00:00"
    assert format_duration(65) == "01:05"
    assert format_duration(3661) == "1:01:01"


# ---------------------------------------------------------------------------
# 7. Playback state machine (fake output stream)
# ---------------------------------------------------------------------------

def _make_cache(tmp_path, generated_formats=None) -> Path:
    # Generated tone WAV (7.88 s) — playback never needed real speech.
    cache = tmp_path / "playback.wav"
    if generated_formats is None:
        from tests.fixtures.fetch_fixtures import write_tone_wav
        src = tmp_path / "tone.wav"
        write_tone_wav(src, duration=BASE_WAV_DURATION_SECONDS)
    else:
        src = generated_formats["wav"]
    decode_to_wav(src, cache)
    return cache


def test_playback_state_machine(tmp_path):
    cache = _make_cache(tmp_path)
    player = AudioPlayer(stream_factory=_FakeOutputStream)
    player.load(cache)
    assert player.state == "idle"
    assert player.duration == pytest.approx(7.88, abs=0.15)
    player.play()
    assert player.is_playing
    time.sleep(0.15)
    assert player.position > 0.0
    player.pause()
    assert player.state == "paused"
    paused_pos = player.position
    time.sleep(0.15)
    assert player.position == pytest.approx(paused_pos, abs=0.05)
    player.play()
    assert player.is_playing
    player.seek(5.0)
    assert player.position == pytest.approx(5.0, abs=0.05)
    player.stop()
    assert player.state == "idle"
    assert player.position == 0.0


def test_playback_seek_clamps(tmp_path):
    cache = _make_cache(tmp_path)
    player = AudioPlayer(stream_factory=_FakeOutputStream)
    player.load(cache)
    assert player.seek(9999) == pytest.approx(player.duration)
    assert player.seek(-5) == 0.0


def test_playback_callback_drains_to_ended(tmp_path):
    cache = _make_cache(tmp_path)
    finished = []
    player = AudioPlayer(stream_factory=_FakeOutputStream)
    player.load(cache, on_finished=lambda: finished.append(True))
    player.play()
    buf = np.zeros((4096, 1), dtype=np.float32)
    for _ in range(40):
        player._callback(buf, 4096, None, None)
        if player.state == "ended":
            break
    assert player.state == "ended"
    assert player.position == pytest.approx(player.duration)
    assert finished == [True]  # notified exactly once


def test_playback_no_output_is_honest_error(tmp_path):
    cache = _make_cache(tmp_path)

    def failing_factory(**kwargs):
        raise RuntimeError("no output device")

    player = AudioPlayer(stream_factory=failing_factory)
    player.load(cache)
    with pytest.raises(PlaybackError):
        player.play()


def test_playback_nothing_loaded():
    player = AudioPlayer(stream_factory=_FakeOutputStream)
    with pytest.raises(PlaybackError):
        player.play()


# ---------------------------------------------------------------------------
# 8. Project save / recovery + DB migration
# ---------------------------------------------------------------------------

def test_project_save_and_load_round_trip(tmp_db, long_generated):
    project = TranscriptionProject.create_from_file(
        "long", long_generated, LONG_DURATION, "wav")
    assert project.total_chunks == 3
    project.save_new(tmp_db)
    assert project.id is not None
    # Chunk 0 done, chunk 1 failed, chunk 2 untouched.
    chunk0 = project.chunks[0]
    chunk0.status = "done"
    chunk0.segments = [TranscriptionSegment(0, 2, "w0"),
                       TranscriptionSegment(2, 4, "w2")]
    project.save_chunk(tmp_db, chunk0)
    chunk1 = project.chunks[1]
    chunk1.status = "failed"
    chunk1.error = "Chunk 1 (25.0s–55.0s) failed after 1 retry: boom"
    project.save_chunk(tmp_db, chunk1)
    project.status = "failed"
    project.save_transcript(tmp_db)

    loaded = TranscriptionProject.load(tmp_db, project.id)
    assert loaded is not None
    assert loaded.title == "long"
    assert loaded.duration == pytest.approx(LONG_DURATION)
    assert loaded.total_chunks == 3
    assert loaded.done_chunks == 1
    assert len(loaded.failed_chunks) == 1
    assert loaded.failed_chunks[0].error.startswith("Chunk 1")
    assert loaded.first_unfinished_index() == 1
    assert loaded.can_resume is True
    assert loaded.progress == pytest.approx(1 / 3)
    assert [s.text for s in loaded.merged_segments()] == ["w0", "w2"]
    assert loaded.transcript_text() == "w0 w2"
    # The stored transcript text matches the merged segments.
    row = tmp_db.get_transcription_project(project.id)
    assert row["transcript"] == "w0 w2"
    assert row["status"] == "failed"


def test_project_load_rebuilds_plan_when_no_chunk_rows(tmp_db, long_generated):
    project = TranscriptionProject.create_from_file(
        "fresh", long_generated, LONG_DURATION, "wav")
    project.save_new(tmp_db)  # no chunk rows written yet
    loaded = TranscriptionProject.load(tmp_db, project.id)
    assert loaded is not None
    assert loaded.total_chunks == 3
    assert loaded.first_unfinished_index() == 0
    assert loaded.can_resume is True


def test_project_unknown_id_returns_none(tmp_db):
    assert TranscriptionProject.load(tmp_db, 99999) is None


def test_database_migrates_pre_phase6_schema(tmp_path):
    """A database created before Phase 6 (no new columns, no chunks
    table) gains the columns + table on open."""
    path = tmp_path / "old.db"
    conn = sqlite3.connect(str(path))
    conn.executescript("""
        CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE transcriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
            source_path TEXT NOT NULL DEFAULT '', transcript TEXT NOT NULL DEFAULT '',
            model TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
    """)
    conn.execute(
        "INSERT INTO transcriptions(title, source_path, transcript, model,"
        " status, created_at, updated_at) VALUES('old', '', 'hi', '',"
        " 'done', '2026-01-01', '2026-01-01')")
    conn.commit()
    conn.close()
    db = Database(path)
    cols = {r["name"] for r in db._conn.execute(
        "PRAGMA table_info(transcriptions)").fetchall()}
    assert {"duration", "format", "language", "chunk_seconds",
            "overlap_seconds"} <= cols
    tables = {r["name"] for r in db._conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    assert "transcription_chunks" in tables
    # The old row is still readable.
    assert db.get_transcription(1)["transcript"] == "hi"
    db.close()


# ---------------------------------------------------------------------------
# 9. Transcription page (headless UI)
# ---------------------------------------------------------------------------

def _wait_until(predicate, timeout=15.0):
    """Pump Qt events until predicate() is True or the timeout hits."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        QApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.05)
    QApplication.processEvents()
    return predicate()


def _stub_installed_model(page, tmp_path):
    """Make the page believe model 'whisper-tiny' is installed, with a
    dummy model dir (the test-double engine ignores its contents)."""
    model_dir = tmp_path / "model"
    model_dir.mkdir(exist_ok=True)
    page._installed_models = [{"id": "whisper-tiny", "name": "Whisper Tiny"}]
    page.model_combo.blockSignals(True)
    page.model_combo.clear()
    page.model_combo.addItem("Whisper Tiny", "whisper-tiny")
    page.model_combo.blockSignals(False)
    page.store.installed_model_path = lambda model_id: model_dir
    page.engine_factory = _TestDoubleChunkEngine
    page._refresh_models = lambda: None


def test_page_import_shows_file_info(window, tmp_path, generated_formats):
    from ui.transcription import TranscriptionPage
    page = window.pages["transcription"]
    assert isinstance(page, TranscriptionPage)
    assert page.import_file(generated_formats["mp3"]) is True
    assert page.project is not None
    assert page.project.total_chunks == 1
    assert "7.88" not in page.file_label.text()  # duration shown as mm:ss
    assert "00:07" in page.file_label.text()
    assert "mp3" in page.file_label.text()
    assert page.start_btn.isEnabled() is False  # no model installed yet
    assert "No speech model installed" in page.model_error_label.text()


def test_page_import_rejects_bad_file(window, tmp_path):
    from ui.transcription import TranscriptionPage
    page = window.pages["transcription"]
    bad = tmp_path / "bad.mp3"
    bad.write_text("not audio", encoding="utf-8")
    assert page.import_file(bad) is False
    assert page.project is None
    assert "Could not import" in page.status_label.text()


def test_page_run_completes_and_saves(window, tmp_path, generated_formats):
    from ui.transcription import TranscriptionPage
    page = window.pages["transcription"]
    _stub_installed_model(page, tmp_path)
    assert page.import_file(generated_formats["wav"]) is True
    page._start_transcription()
    assert _wait_until(lambda: page._worker is None, timeout=15)
    assert page.project.status == "done"
    assert page.segments_table.rowCount() == 4  # (0,2),(2,4),(4,6),(6,7.88)
    assert page.segments_table.item(0, 2).text() == "w0"
    assert page.segments_table.item(3, 2).text() == "w6"
    assert "w0\nw2\nw4\nw6" in page.transcript_edit.toPlainText()
    # Saved to the database (transcript + chunk row).
    row = window.db.get_transcription_project(page.project.id)
    assert row["status"] == "done"
    assert row["transcript"] == "w0 w2 w4 w6"
    assert len(window.db.get_chunk_states(page.project.id)) == 1
    assert page.status_label.text().startswith("Done")


def test_page_cancel_keeps_finished_chunks_and_resumes(window, tmp_path, long_generated):
    from ui.transcription import TranscriptionPage
    page = window.pages["transcription"]
    _stub_installed_model(page, tmp_path)
    # Slow the double down so Cancel lands mid-run.
    page.engine_factory = lambda: _TestDoubleChunkEngine(delay=0.4)
    assert page.import_file(long_generated) is True
    page._start_transcription()
    assert _wait_until(lambda: page.progress_bar.value() > 0, timeout=10)
    page._cancel_transcription()
    assert _wait_until(lambda: page._worker is None, timeout=15)
    assert page.project.status == "cancelled"
    assert page.project.done_chunks >= 1
    assert page.project.done_chunks < 3
    assert page.segments_table.rowCount() > 0
    # Resume: the finished chunks are NOT re-transcribed.
    page.engine_factory = _TestDoubleChunkEngine
    page._start_transcription()
    assert _wait_until(lambda: page._worker is None, timeout=15)
    assert page.project.status == "done"
    assert page.segments_table.rowCount() == 34


def test_page_segment_edit_and_search_replace(window, tmp_path, generated_formats):
    from ui.transcription import TranscriptionPage
    page = window.pages["transcription"]
    _stub_installed_model(page, tmp_path)
    assert page.import_file(generated_formats["wav"]) is True
    page._start_transcription()
    assert _wait_until(lambda: page._worker is None, timeout=15)
    # Edit a segment in place.
    page.segments_table.setCurrentCell(1, 2)
    page.segments_table.item(1, 2).setText("EDITED")
    page._segment_text_edited(1, 2)
    assert page._segments[1].text == "EDITED"
    assert "EDITED" in page.transcript_edit.toPlainText()
    row = window.db.get_transcription_project(page.project.id)
    assert "EDITED" in row["transcript"]
    # Search & replace across segments.
    page.find_edit.setCurrentText("w4")
    page.replace_edit.setCurrentText("FOUR")
    page._replace_all()
    assert page._segments[2].text == "FOUR"
    assert "Replaced 1 occurrence" in page.status_label.text()
    # Find next selects the row.
    page.find_edit.setCurrentText("FOUR")
    page._find_next()
    assert page.segments_table.currentRow() == 2


def test_page_apply_text_edits_needs_matching_line_count(window, tmp_path, generated_formats):
    from ui.transcription import TranscriptionPage
    page = window.pages["transcription"]
    _stub_installed_model(page, tmp_path)
    assert page.import_file(generated_formats["wav"]) is True
    page._start_transcription()
    assert _wait_until(lambda: page._worker is None, timeout=15)
    # Wrong line count: nothing changes.
    page.transcript_edit.setPlainText("only one line")
    page._apply_text_edits()
    assert page._segments[0].text == "w0"
    assert "Could not apply edits" in page.status_label.text()
    # Matching lines: applied.
    page.transcript_edit.setPlainText("one\ntwo\nthree\nfour")
    page._apply_text_edits()
    assert [s.text for s in page._segments] == ["one", "two", "three", "four"]
    assert "Edits applied" in page.status_label.text()


def test_page_export_all_formats(window, tmp_path, generated_formats):
    from ui.transcription import TranscriptionPage
    page = window.pages["transcription"]
    _stub_installed_model(page, tmp_path)
    assert page.import_file(generated_formats["wav"]) is True
    page._start_transcription()
    assert _wait_until(lambda: page._worker is None, timeout=15)
    for fmt in ("txt", "srt", "vtt", "json", "docx"):
        out = page.export_to(fmt, tmp_path / f"out.{fmt}")
        assert out is not None and out.exists(), fmt
    srt = parse_srt((tmp_path / "out.srt").read_text(encoding="utf-8"))
    assert [s.text for s in srt] == ["w0", "w2", "w4", "w6"]
    vtt = parse_vtt((tmp_path / "out.vtt").read_text(encoding="utf-8"))
    assert [s.text for s in vtt] == ["w0", "w2", "w4", "w6"]
    data = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))
    assert len(data["segments"]) == 4
    assert (tmp_path / "out.txt").read_text(encoding="utf-8") == "w0 w2 w4 w6"


def test_page_segment_click_seeks_playback(window, tmp_path, generated_formats):
    from ui.transcription import TranscriptionPage
    page = window.pages["transcription"]
    page.player = AudioPlayer(stream_factory=_FakeOutputStream)
    _stub_installed_model(page, tmp_path)
    assert page.import_file(generated_formats["wav"]) is True
    page._start_transcription()
    assert _wait_until(lambda: page._worker is None, timeout=15)
    page._segment_clicked(2, 2)  # segment (4,6)
    assert page.player.is_playing
    assert page.player.position == pytest.approx(4.0, abs=0.3)
    page.player.stop()


def test_page_reopen_project_resumes(window, tmp_path, long_generated):
    from ui.transcription import TranscriptionPage
    page = window.pages["transcription"]
    _stub_installed_model(page, tmp_path)
    page.engine_factory = lambda: _TestDoubleChunkEngine(delay=0.4)
    assert page.import_file(long_generated) is True
    project_id = page.project.id
    page._start_transcription()
    assert _wait_until(lambda: page.progress_bar.value() > 0, timeout=10)
    page._cancel_transcription()
    assert _wait_until(lambda: page._worker is None, timeout=15)
    done_before = page.project.done_chunks
    assert 0 < done_before < 3
    # Reopen the same project from the database and resume it.
    page.engine_factory = _TestDoubleChunkEngine
    assert page.open_project(project_id) is True
    assert page.project.done_chunks == done_before
    assert "Resume" in page.start_btn.text()
    page._start_transcription()
    assert _wait_until(lambda: page._worker is None, timeout=15)
    assert page.project.status == "done"
    assert page.segments_table.rowCount() == 34
