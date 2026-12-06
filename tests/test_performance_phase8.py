"""Phase 8 — performance and quality tests.

Headless (QT_QPA_PLATFORM=offscreen). Covers, per docs/phase8.md:

* startup: heavy libraries are NOT imported at app start (checked in
  a fresh subprocess, since sys.modules is process-global), and
  import+create stays under a recorded bound;
* Low-memory mode: the setting, the autosave floor, the counts
  debounce, the playback-cache cap, engine unload after a run vs
  reuse otherwise, and cache eviction on toggle;
* large documents: open / count / keystroke / save timings on a
  ~1 MB, 10,000-paragraph document;
* long audio: the chunked pipeline's memory stays bounded over a
  10-minute clip (chunk-at-a-time, temp files cleaned up);
* privacy: no telemetry/analytics identifiers or network calls in
  our own code (only user-initiated model downloads), and no
  document/transcript text in the activity log;
* the Phase 7 fix: programmatic editor.undo() now suppresses the
  autocorrect re-apply, like the keyboard/toolbar paths.

Test doubles in this file only (labelled, never in the product):

* ``_CountingDoubleEngine`` — counts load/unload calls and emits
  one segment per 2 s of non-silent audio. It does NOT recognise
  speech.
"""

import json
import os
import re
import subprocess
import sys
import tempfile
import textwrap
import time
import wave
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtGui import QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app.configuration import (
    count_debounce_ms,
    effective_autosave_interval_seconds,
    is_low_memory,
    playback_cache_max_seconds,
)
from database.database import Database
from engine.transcription.audio_import import decode_to_wav, probe_audio
from engine.transcription.pipeline import ChunkedTranscriber
from engine.transcription.project import TranscriptionProject
from engine.voice.asr import (
    ASREngine,
    TranscriptionResult,
    TranscriptionSegment,
)
from engine.voice.audio import load_wav_mono_16k, write_wav
from ui.transcription import TranscriptionPage

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Measured on this Linux VM (see docs/phase8.md §1): import of
# app.application ~0.19 s, create_app+show ~0.43 s, total ~0.62 s
# after the Phase 8 lazy-import work (was ~1.05 s before). The 5 s
# bound leaves room for a slower / loaded machine; it guards
# against a regression that drags a heavy library back into the
# startup path, not against 100 ms of noise.
STARTUP_TIME_BOUND_SECONDS = 5.0
# Measured idle RSS after startup on this VM: ~101 MB. The bound is
# deliberately loose (a machine with more fonts / a different Qt
# build will differ); it guards against a heavy library being
# loaded at startup, which previously cost ~20 MB.
STARTUP_RSS_BOUND_MB = 300.0


def _rss_mb() -> float | None:
    """Current RSS of this process in MB, or None where the platform
    has no /proc (e.g. Windows) — callers must tolerate None."""
    try:
        with open("/proc/self/status") as handle:
            for line in handle:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024.0
    except OSError:
        return None
    return None


def _make_tone_wav(path: Path, seconds: float) -> Path:
    """Write a 16 kHz mono WAV: 1 s tone bursts every 10 s, silence
    otherwise (so a test engine can tell speech from silence)."""
    sr = 16000
    n = int(sr * seconds)
    t = np.arange(n, dtype=np.float32) / sr
    tone = (0.2 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    tone[(t % 10) > 1] = 0
    return write_wav(path, tone, sr)


class _CountingDoubleEngine(ASREngine):
    """TEST DOUBLE. Counts load/unload; emits one segment per 2 s
    of non-silent chunk audio. Does NOT recognise speech."""

    name = "test-double counting engine (NOT A REAL BACKEND)"
    instances: list = []

    def __init__(self):
        super().__init__()
        self.load_calls = 0
        self.unload_calls = 0
        _CountingDoubleEngine.instances.append(self)

    @classmethod
    def is_available(cls):
        return True

    def load(self, model_path, model_id=""):
        self.load_calls += 1
        self.model_path = Path(model_path) if model_path else None
        self.model_id = model_id
        self._loaded = True

    def transcribe_segments(self, wav_path, language="am"):
        audio = load_wav_mono_16k(wav_path)
        duration = len(audio) / 16000.0
        if len(audio) == 0 or float(np.sqrt(np.mean(audio ** 2))) < 1e-4:
            return
        t = 0.0
        while t < duration:
            yield TranscriptionSegment(
                start=t, end=min(t + 2.0, duration),
                text=f"w{int(t)}")
            t += 2.0

    def transcribe(self, wav_path, language="am"):
        segments = list(self.transcribe_segments(wav_path, language))
        return TranscriptionResult(
            text="".join(s.text for s in segments), segments=segments,
            language=language, model_id=self.model_id)

    def unload(self):
        self.unload_calls += 1
        self._loaded = False


# ----------------------------------------------------------------------
# 1. Startup: lazy imports + time + idle memory (fresh subprocess)
# ----------------------------------------------------------------------

_STARTUP_DRIVER = textwrap.dedent("""\
    import json, os, sys, tempfile, time
    from pathlib import Path
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    sys.path.insert(0, __ROOT__)
    from PySide6.QtWidgets import QApplication
    t0 = time.perf_counter()
    import app.application
    t_import = time.perf_counter() - t0
    from database.database import Database
    tmp = Path(tempfile.mkdtemp(prefix="geezflow-startup-"))
    db = Database(tmp / "startup.db")
    t0 = time.perf_counter()
    app, db, window = app.application.create_app(db=db)
    window.show()
    QApplication.processEvents()
    t_create = time.perf_counter() - t0
    with open("/proc/self/status") as handle:
        rss = next(int(l.split()[1]) / 1024.0 for l in handle
                   if l.startswith("VmRSS:"))
    print(json.dumps({
        "import_s": round(t_import, 3),
        "create_s": round(t_create, 3),
        "total_s": round(t_import + t_create, 3),
        "rss_mb": round(rss, 1),
        "heavy": {name: (name in sys.modules) for name in
                  ["faster_whisper", "sounddevice", "av", "numpy",
                   "docx"]},
    }))
    window.close()
    db.close()
    """)


def test_startup_lazy_imports_time_and_idle_memory(tmp_path):
    """Heavy libraries must NOT be imported at app startup.

    Runs the app in a fresh subprocess (sys.modules is
    process-global, so an in-process check would see whatever
    earlier tests already imported). Measured after the fix:
    import ~0.19 s, create+show ~0.43 s, idle RSS ~101 MB.
    """
    driver = tmp_path / "startup_driver.py"
    driver.write_text(
        _STARTUP_DRIVER.replace("__ROOT__", repr(str(PROJECT_ROOT))),
        encoding="utf-8")
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    proc = subprocess.run(
        [sys.executable, str(driver)], cwd=str(PROJECT_ROOT),
        capture_output=True, text=True, env=env, timeout=120)
    assert proc.returncode == 0, f"startup driver failed: {proc.stderr[-2000:]}"
    json_lines = [line for line in proc.stdout.splitlines()
                  if line.startswith("{")]
    assert json_lines, f"no JSON report in driver output: {proc.stdout[-500:]}"
    report = json.loads(json_lines[-1])
    assert report["heavy"] == {
        "faster_whisper": False, "sounddevice": False, "av": False,
        "numpy": False, "docx": False,
    }, f"heavy module loaded at startup: {report['heavy']}"
    assert report["total_s"] < STARTUP_TIME_BOUND_SECONDS, (
        f"startup took {report['total_s']} s "
        f"(bound {STARTUP_TIME_BOUND_SECONDS} s)")
    assert report["rss_mb"] < STARTUP_RSS_BOUND_MB, (
        f"idle RSS {report['rss_mb']} MB "
        f"(bound {STARTUP_RSS_BOUND_MB} MB)")


# ----------------------------------------------------------------------
# 2. Low-memory mode: setting + helpers
# ----------------------------------------------------------------------

def test_low_memory_mode_defaults_off_and_helpers(tmp_db):
    assert is_low_memory(tmp_db) is False
    assert tmp_db.get_setting("low_memory_mode") is None  # not seeded yet
    assert effective_autosave_interval_seconds(tmp_db) == 30
    assert count_debounce_ms(tmp_db) == 150
    assert playback_cache_max_seconds(tmp_db) is None


def test_low_memory_mode_floors_autosave_and_debounce(tmp_db):
    tmp_db.set_setting("autosave_interval", "5")
    assert effective_autosave_interval_seconds(tmp_db) == 5
    tmp_db.set_setting("low_memory_mode", "true")
    assert is_low_memory(tmp_db) is True
    assert effective_autosave_interval_seconds(tmp_db) == 60
    assert count_debounce_ms(tmp_db) == 500
    assert playback_cache_max_seconds(tmp_db) == 600.0
    tmp_db.set_setting("autosave_interval", "120")
    assert effective_autosave_interval_seconds(tmp_db) == 120
    tmp_db.set_setting("low_memory_mode", "false")
    assert effective_autosave_interval_seconds(tmp_db) == 120
    assert count_debounce_ms(tmp_db) == 150
    assert playback_cache_max_seconds(tmp_db) is None


# ----------------------------------------------------------------------
# 3. Low-memory mode: editor debounce + autosave floor (live)
# ----------------------------------------------------------------------

def test_low_memory_mode_editor_debounce_and_autosave_floor(window, tmp_db):
    editor = window.pages["quick_typing"]
    editor.set_input_language("english")
    assert editor._count_timer.interval() == 150
    tmp_db.set_setting("autosave_interval", "5")
    tmp_db.set_setting("low_memory_mode", "true")
    window.pages["settings"].low_memory_check.setChecked(True)
    assert tmp_db.get_setting("low_memory_mode") == "true"
    assert editor._count_timer.interval() == 500
    editor.confirm_handler = lambda title, text: True
    editor.new_document()
    editor.editor.insertPlainText("x")
    assert editor._autosave_timer.interval() == 60_000
    window.pages["settings"].low_memory_check.setChecked(False)
    assert editor._count_timer.interval() == 150
    editor.editor.insertPlainText("y")
    assert editor._autosave_timer.interval() == 5_000


# ----------------------------------------------------------------------
# 4. Low-memory mode: engine unload vs reuse (pipeline)
# ----------------------------------------------------------------------

def test_pipeline_unloads_engine_after_run_by_default(tmp_path):
    wav = _make_tone_wav(tmp_path / "short.wav", 35.0)
    _CountingDoubleEngine.instances.clear()
    transcriber = ChunkedTranscriber(
        wav, engine_factory=_CountingDoubleEngine,
        model_path=None, model_id="double", language="am")
    result = transcriber.run()
    assert result["status"] == "done"
    engine = _CountingDoubleEngine.instances[-1]
    assert engine.load_calls == 1
    assert engine.unload_calls == 1
    assert engine.is_loaded is False
    assert transcriber.engine is None


def test_pipeline_keep_loaded_reuses_engine_and_close_unloads(tmp_path):
    wav = _make_tone_wav(tmp_path / "short.wav", 35.0)
    _CountingDoubleEngine.instances.clear()
    shared = _CountingDoubleEngine()
    transcriber = ChunkedTranscriber(
        wav, engine_factory=lambda: shared,
        model_path=None, model_id="double", language="am",
        keep_loaded=True)
    assert transcriber.run()["status"] == "done"
    assert shared.is_loaded is True
    assert shared.load_calls == 1
    assert shared.unload_calls == 0
    assert transcriber.engine is shared
    # A second run with the same model reuses it: no second load.
    transcriber2 = ChunkedTranscriber(
        wav, engine_factory=lambda: shared,
        model_path=None, model_id="double", language="am",
        keep_loaded=True)
    assert transcriber2.run()["status"] == "done"
    assert shared.load_calls == 1
    assert shared.unload_calls == 0
    transcriber2.close()
    assert shared.is_loaded is False
    assert shared.unload_calls == 1
    transcriber2.close()  # safe to call twice
    assert shared.unload_calls == 1


# ----------------------------------------------------------------------
# 5. Low-memory mode: playback cache cap + eviction on toggle
# ----------------------------------------------------------------------

def _wav_duration(path: Path) -> float:
    with wave.open(str(path), "rb") as handle:
        return handle.getnframes() / handle.getframerate()


def test_playback_cache_cap_truncates_long_audio(tmp_path):
    wav = _make_tone_wav(tmp_path / "long.wav", 65.0)
    assert probe_audio(wav).duration == pytest.approx(65.0, abs=0.1)
    capped = tmp_path / "capped.wav"
    decode_to_wav(wav, capped, max_seconds=10.0)
    assert _wav_duration(capped) == pytest.approx(10.0, abs=0.2)
    assert capped.stat().st_size < wav.stat().st_size
    full = tmp_path / "full.wav"
    decode_to_wav(wav, full)
    assert _wav_duration(full) == pytest.approx(65.0, abs=0.2)


def test_low_memory_mode_evicts_cached_engine_on_refresh(qapp, tmp_db):
    page = TranscriptionPage(tmp_db, "en")

    class _FakeEngine:
        def __init__(self):
            self.is_loaded = True
            self.unloaded = False

        def unload(self):
            self.is_loaded = False
            self.unloaded = True

    engine = _FakeEngine()
    page._cached_engine = engine
    tmp_db.set_setting("low_memory_mode", "true")
    page.refresh()
    assert engine.unloaded is True
    assert page._cached_engine is None
    page.close()


def test_playback_duration_follows_cache_cap(qapp, tmp_db, tmp_path):
    wav = _make_tone_wav(tmp_path / "65s.wav", 65.0)
    project = TranscriptionProject.create_from_file(
        "Cap test", wav, 65.0, "wav")
    project.save_new(tmp_db)
    page = TranscriptionPage(tmp_db, "en")
    assert page.open_project(project.id)
    assert page._playback_duration() == pytest.approx(65.0)
    tmp_db.set_setting("low_memory_mode", "true")
    assert page._playback_duration() == pytest.approx(65.0)
    wav_long = _make_tone_wav(tmp_path / "620s.wav", 620.0)
    project2 = TranscriptionProject.create_from_file(
        "Long cap test", wav_long, 620.0, "wav")
    project2.save_new(tmp_db)
    assert page.open_project(project2.id)
    assert page._playback_duration() == pytest.approx(600.0)
    page.close()


# ----------------------------------------------------------------------
# 6. Large documents: open / count / keystroke / save timings
# ----------------------------------------------------------------------

def _large_document_text() -> str:
    para = ("word " * 20).strip()
    return "\n\n".join(f"{para} {i}" for i in range(10000))


def test_large_document_open_edit_save_timings(window):
    """~1 MB / 10,000 paragraphs: measured after the Phase 8 fix —
    open ~0.05 s, full recount ~17 ms, keystroke ~0.4 ms (was
    ~145 ms before the fix: _current_word_range scanned the whole
    document per keystroke), save ~0.01 s. Bounds are generous.
    """
    text = _large_document_text()
    assert len(text) > 1_000_000
    editor = window.pages["quick_typing"]
    editor.confirm_handler = lambda title, text: True
    editor.set_input_language("english")
    # Time setPlainText on its own: the processEvents() drain after
    # it can take seconds under full-suite load (7.7 s observed in
    # the full run vs 0.05 s standalone — machine load, not the
    # editor), so only the plain-text call itself gets a tight
    # bound; the drain gets a loose one.
    t0 = time.perf_counter()
    editor.editor.setPlainText(text)
    assert time.perf_counter() - t0 < 2.0
    t0 = time.perf_counter()
    QApplication.processEvents()
    assert time.perf_counter() - t0 < 15.0
    t0 = time.perf_counter()
    words, chars, paras = editor.update_counts()
    assert time.perf_counter() - t0 < 0.5
    assert (words, paras) == (210000, 10000)  # 21 words x 10,000 paras
    cursor = editor.editor.textCursor()
    cursor.movePosition(QTextCursor.End)
    editor.editor.setTextCursor(cursor)
    t0 = time.perf_counter()
    editor.editor.insertPlainText("x")
    QApplication.processEvents()
    assert time.perf_counter() - t0 < 0.25
    t0 = time.perf_counter()
    doc_id = editor.save()
    assert time.perf_counter() - t0 < 1.0
    assert doc_id is not None
    # A dirty autosave rewrites the same ~1 MB: still fast.
    editor.editor.insertPlainText("y")
    t0 = time.perf_counter()
    editor.autosave_now()
    assert time.perf_counter() - t0 < 1.0
    # Stop the pending timers: after this test the fixture closes
    # the database, and a timer firing later would hit the closed
    # db (harmless Qt stderr noise, but avoidable).
    editor._autosave_timer.stop()
    editor._count_timer.stop()


def test_large_document_counts_stay_correct_after_fix(window):
    """The block-local word scan must agree with the old whole-text
    scan: the word before the cursor is found at the start, middle
    and end of a document, and not when the cursor follows a space.
    """
    editor = window.pages["quick_typing"]
    editor.confirm_handler = lambda title, text: True
    editor.set_input_language("english")
    editor.editor.setPlainText("hello world\n\nsecond para here")
    cursor = editor.editor.textCursor()
    cursor.setPosition(5)  # after "hello"
    editor.editor.setTextCursor(cursor)
    assert editor._current_word_range() == (0, 5, "hello")
    cursor.setPosition(11)  # after "world"
    editor.editor.setTextCursor(cursor)
    assert editor._current_word_range() == (6, 11, "world")
    cursor.setPosition(12)  # after the newline: no word
    editor.editor.setTextCursor(cursor)
    assert editor._current_word_range() is None
    cursor.movePosition(QTextCursor.End)
    editor.editor.setTextCursor(cursor)
    assert editor._current_word_range() == (25, 29, "here")


# ----------------------------------------------------------------------
# 7. Long audio: bounded memory over a 10-minute clip
# ----------------------------------------------------------------------

def test_long_audio_pipeline_memory_stays_bounded(tmp_path):
    """10 minutes of audio, 24 chunks: RSS sampled after every
    chunk must not trend upward with duration. Measured: growth
    from chunk 2 to the last chunk < 5 MB (segments are proportional
    to words, not audio bytes). Temp chunk files are cleaned up.
    """
    wav = _make_tone_wav(tmp_path / "ten-min.wav", 600.0)
    samples: list[float | None] = []
    # Snapshot pre-existing chunk dirs: the temp dir may already hold
    # unrelated geezflow-chunk-* entries (e.g. from other tooling);
    # only dirs created by THIS run count as leftovers.
    chunk_glob = Path(tempfile.gettempdir()).glob("geezflow-chunk-*")
    pre_existing = set(chunk_glob)

    def progress(done, total):
        samples.append(_rss_mb())

    before = _rss_mb()
    result = ChunkedTranscriber(
        wav, engine_factory=_CountingDoubleEngine,
        model_path=None, model_id="double", language="am",
        progress_cb=progress).run()
    after = _rss_mb()
    assert result["status"] == "done"
    assert len(result["chunks"]) == 24
    assert len(result["segments"]) > 0
    assert len(samples) == 24
    if before is not None and after is not None and all(
            s is not None for s in samples):
        growth = max(samples[2:]) - min(samples[2:])
        assert growth < 30.0, f"RSS drifted {growth:.1f} MB over the run"
        assert after - before < 50.0, (
            f"RSS grew {after - before:.1f} MB over a 10-minute run")
    leftovers = [p for p in Path(tempfile.gettempdir()).glob(
        "geezflow-chunk-*") if p not in pre_existing]
    assert leftovers == [], f"chunk temp dirs left behind: {leftovers}"


# ----------------------------------------------------------------------
# 8. Privacy audit
# ----------------------------------------------------------------------

_TELEMETRY_PATTERNS = [
    "telemetry", "analytics", "sentry", "posthog", "mixpanel",
    "amplitude", "crashlytics", "track_event", "google-analytics",
    "segment.io",
]


def test_privacy_no_telemetry_or_network_in_app_code():
    """Our own code has no analytics/telemetry, no requests/socket
    use, and no direct Hugging Face client. The only network call
    in the app is urllib in engine/voice/model_store.py — the
    user-initiated model download. (faster-whisper itself uses
    huggingface-hub internally when a model is loaded by name;
    that is third-party code, not ours, and only runs when the user
    installs/loads a model.)
    """
    roots = [PROJECT_ROOT / name
             for name in ("app", "database", "engine", "ui")]
    urllib_files: list[str] = []
    for root in roots:
        for path in sorted(root.rglob("*.py")):
            text = path.read_text(encoding="utf-8")
            lowered = text.lower()
            for pattern in _TELEMETRY_PATTERNS:
                assert pattern not in lowered, (
                    f"{pattern!r} found in {path.relative_to(PROJECT_ROOT)}")
            assert "import requests" not in text, f"requests in {path}"
            assert "import socket" not in text, f"socket in {path}"
            assert "huggingface_hub" not in text, (
                f"huggingface_hub in {path}")
            assert "logging." not in text, (
                f"logging module use in {path} — the app logs through "
                "Database.log_activity only")
            if "urllib" in text:
                urllib_files.append(str(path.relative_to(PROJECT_ROOT)))
    assert urllib_files == ["engine/voice/model_store.py"], (
        f"urllib used outside the model downloader: {urllib_files}")


def test_privacy_activity_log_never_contains_document_text(window):
    """Save a document whose body contains a unique string; the
    string must not appear in any activity-log detail (titles are
    logged; body text never is)."""
    editor = window.pages["quick_typing"]
    editor.confirm_handler = lambda title, text: True
    marker = "PRIVACY-MARKER-8f3a1-body-text"
    doc_id = editor.db.create_document(
        "Privacy probe", content=f"body with {marker} inside",
        workspace="quick_typing")
    assert editor.open_document(doc_id)
    editor.save()
    details = [row["detail"] for row in editor.db.list_activity(limit=50)]
    assert not any(marker in detail for detail in details)
    assert editor.db.get_document(doc_id)["content"].find(marker) >= 0


def test_privacy_voice_log_never_contains_transcript_text(window):
    """The voice-typing activity entry must not contain the
    recognised text (Phase 8 fix: it used to log the first line).
    The transcription record itself still keeps the text."""
    voice_page = window.pages["voice_typing"]
    marker = "PRIVACY-VOICE-9c2b7-recognised-words"
    voice_page._last_model_id = "test-model"
    voice_page.text_edit.setPlainText(f"recognised {marker} here")
    voice_page._on_transcribed("ignored")
    details = [row["detail"] for row in
               voice_page.db.list_activity(limit=50)]
    assert not any(marker in detail for detail in details)
    assert any("Voice typing transcribed" in row["event"]
               for row in voice_page.db.list_activity(limit=50))
    rows = voice_page.db.list_transcriptions(limit=5)
    assert rows, "the transcription record itself must still be saved"
    saved = voice_page.db.get_transcription(rows[0]["id"])
    assert marker in saved["transcript"]


# ----------------------------------------------------------------------
# 9. Phase 7 fix: programmatic editor.undo() suppresses autocorrect
# ----------------------------------------------------------------------

def test_programmatic_editor_undo_suppresses_autocorrect(window):
    """Phase 7 left this open: a programmatic editor.undo() call
    bypassed the autocorrect-undo suppression, so Ctrl+Z appeared
    to do nothing (the correction was re-applied). The suppression
    now lives in the undo path itself (ui/editor_page.py
    _EditorTextEdit), so every undo — toolbar, keyboard, or
    programmatic — is covered."""
    from engine.dictionary import PersonalDictionary

    dictionary = PersonalDictionary(window.db)
    dictionary.add("teh", "correction", "the")
    window.db.set_setting("autocorrect", "true")
    editor = window.pages["quick_typing"]
    window.set_input_language("english")
    editor.confirm_handler = lambda title, text: True
    editor.new_document()
    editor.editor.setFocus()
    QTest.keyClicks(editor.editor, "teh ")
    assert editor.editor.toPlainText() == "the "
    editor.editor.undo()  # programmatic — the previously broken path
    QApplication.processEvents()
    assert editor.editor.toPlainText() == "teh "
    window.db.set_setting("autocorrect", "false")
