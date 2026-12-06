"""Phase 5 voice typing tests: recorder state machine, microphone
enumeration, model manager logic, ASR backend, voice page pipeline.

Headless (QT_QPA_PLATFORM=offscreen). No microphone hardware exists
on this machine, so:

* Recording is driven through a fake capture stream (clearly a
  test seam, not a fake microphone presented as real).
* The ASR *pipeline* tests use a test-double engine that is defined
  IN THIS FILE ONLY, labelled as such, and used solely to prove the
  page's state machine / save / insert / retry wiring. It never
  ships in the product and never pretends to recognise speech.
* The REAL backend is tested separately, gated on availability:
  faster-whisper + the stock tiny model on a generated silence clip
  (must return empty text) and on the real FLEURS Amharic fixture
  clip (must detect Amharic). The Shook Tiny real-audio test runs
  only when GEEZFLOW_SHOOK_CT2_DIR points at a converted
  CTranslate2 directory (see docs/phase5.md §4 for how it was
  produced and what it returned); otherwise it skips with a clear
  reason instead of faking a pass.
"""

import json
import os
import threading
import wave
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from database.database import Database
from engine.voice import (
    FasterWhisperEngine,
    InputDevice,
    ModelStore,
    ModelStoreError,
    Recorder,
    RecorderError,
    list_input_devices,
)
from engine.voice.asr import ASREngine, TranscriptionResult, TranscriptionSegment
from engine.voice.audio import load_wav_mono_16k, write_wav
from tests.fixtures.fetch_fixtures import (
    FixtureUnavailable,
    ensure_base_wav,
    write_tone_wav,
)
from ui.model_manager import ModelManagerPage
from ui.voice_typing import VoiceTypingPage

# Phase 9 fixture scheme (see tests/fixtures/README.md): the real
# FLEURS clip is fetched on demand by the real-backend tests below
# (and skipped cleanly when offline + absent). Every other test
# here uses generated audio or no audio at all.
FIXTURES = Path(__file__).parent / "fixtures"


def _real_amharic_clip():
    """The real FLEURS am-001 clip (fetched if absent).

    Skips cleanly when offline and the fixture is absent.
    """
    try:
        return ensure_base_wav()
    except FixtureUnavailable as exc:
        pytest.skip(f"real Amharic fixture unavailable: {exc}")


# ---------------------------------------------------------------------------
# Test doubles (test file only — never in the product)
# ---------------------------------------------------------------------------

class _TestDoubleASREngine(ASREngine):
    """TEST DOUBLE. Returns fixed text; used only to prove the voice
    page's pipeline (stop -> transcribe -> save -> insert). It does
    NOT recognise speech and must never be mistaken for a real backend."""

    name = "test-double (NOT A REAL BACKEND)"

    def __init__(self, text="ሰላም ዓለም", fail=False):
        super().__init__()
        self._text = text
        self._fail = fail
        self.loaded_path = None

    @classmethod
    def is_available(cls):
        return True

    def load(self, model_path, model_id=""):
        self.loaded_path = Path(model_path)
        self.model_id = model_id
        self._loaded = True

    def transcribe(self, wav_path, language="am"):
        if self._fail:
            raise RuntimeError("test-double forced failure")
        return TranscriptionResult(
            text=self._text,
            segments=[TranscriptionSegment(0.0, 1.0, self._text)],
            language=language, model_id=self.model_id)

    def transcribe_segments(self, wav_path, language="am"):
        if self._fail:
            raise RuntimeError("test-double forced failure")
        yield TranscriptionSegment(0.0, 1.0, self._text)

    def unload(self):
        self._loaded = False


class _FakeStream:
    """Fake sounddevice InputStream: the test pushes chunks through it."""

    def __init__(self, **kwargs):
        self.callback = kwargs.get("callback")
        self.started = False

    def emit(self, chunk):
        if self.callback is not None:
            self.callback(np.asarray(chunk, dtype=np.float32),
                          len(chunk), None, None)

    def start(self):
        self.started = True

    def stop(self):
        self.started = False

    def close(self):
        pass


def _fake_capture_factory(recorder, device=None):
    """Capture factory returning a SoundDeviceCapture driven by a fake stream."""
    from engine.voice.recorder import SoundDeviceCapture
    capture = SoundDeviceCapture(recorder, device=device,
                                 stream_factory=_FakeStream)
    return capture


def _sine_chunk(freq=440.0, n=1024, sr=16000, amp=0.5):
    t = np.arange(n) / sr
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def _wait_until(pred, timeout_ms=10000):
    """Poll pred() while processing Qt events (QTest.qWaitFor is not
    available in this PySide6 build)."""
    import time
    deadline = time.monotonic() + timeout_ms / 1000.0
    while time.monotonic() < deadline:
        if pred():
            return True
        QTest.qWait(50)
    return bool(pred())


def _write_silence_wav(path: Path, seconds=2.0):
    write_wav(path, np.zeros(int(16000 * seconds), dtype=np.float32))


# ---------------------------------------------------------------------------
# Recorder state machine
# ---------------------------------------------------------------------------

def test_recorder_start_pause_resume_stop():
    rec = Recorder()
    assert rec.state == Recorder.IDLE
    rec.start()
    assert rec.is_recording
    assert rec.feed(_sine_chunk())
    assert rec.sample_count == 1024
    assert rec.level > 0
    rec.pause()
    assert rec.is_paused
    assert rec.feed(_sine_chunk()) is False  # paused: frames dropped
    assert rec.sample_count == 1024
    rec.resume()
    assert rec.is_recording
    assert rec.feed(_sine_chunk())
    samples = rec.stop()
    assert rec.state == Recorder.STOPPED
    assert len(samples) == 2048
    rec.reset()
    assert rec.state == Recorder.IDLE
    assert rec.sample_count == 0


def test_recorder_pause_then_stop_keeps_audio():
    rec = Recorder()
    rec.start()
    rec.feed(_sine_chunk())
    rec.pause()
    samples = rec.stop()  # stop from paused is legal
    assert len(samples) == 1024


def test_recorder_cancel_discards():
    rec = Recorder()
    rec.start()
    rec.feed(_sine_chunk())
    rec.cancel()
    assert rec.state == Recorder.IDLE
    assert rec.sample_count == 0
    assert len(rec.samples()) == 0


def test_recorder_invalid_transitions_raise():
    rec = Recorder()
    with pytest.raises(RecorderError):
        rec.pause()
    with pytest.raises(RecorderError):
        rec.resume()
    with pytest.raises(RecorderError):
        rec.stop()
    with pytest.raises(RecorderError):
        rec.cancel()
    rec.start()
    with pytest.raises(RecorderError):
        rec.start()
    with pytest.raises(RecorderError):
        rec.resume()


def test_recorder_elapsed_excludes_pause(monkeypatch):
    import engine.voice.recorder as rec_mod
    now = [1000.0]
    monkeypatch.setattr(rec_mod.time, "monotonic", lambda: now[0])
    rec = Recorder()
    rec.start()            # t=1000
    now[0] = 1005.0
    rec.pause()            # 5 s recorded
    now[0] = 1015.0        # 10 s paused
    assert rec.elapsed == pytest.approx(5.0)
    rec.resume()
    now[0] = 1018.0
    assert rec.elapsed == pytest.approx(8.0)


# ---------------------------------------------------------------------------
# Microphone enumeration (no hardware on this machine)
# ---------------------------------------------------------------------------

def test_list_input_devices_no_crash_and_returns_list():
    devices = list_input_devices()
    assert isinstance(devices, list)
    for dev in devices:
        assert isinstance(dev, InputDevice)
        assert dev.channels > 0


def test_list_input_devices_empty_when_portaudio_missing(monkeypatch):
    import sys
    import engine.voice.recorder as rec_mod

    class _Broken:
        def query_devices(self):
            raise OSError("PortAudio library not found")
    monkeypatch.setitem(sys.modules, "sounddevice", _Broken())
    assert rec_mod.list_input_devices() == []


def test_sounddevice_import_failure_is_graceful_on_this_vm():
    # On this VM PortAudio is installed via libportaudio2 but there is
    # no audio hardware: enumeration must be [] (no fake device).
    assert list_input_devices() == []


# ---------------------------------------------------------------------------
# WAV helpers
# ---------------------------------------------------------------------------

def test_wav_round_trip_and_resample(tmp_path):
    path = tmp_path / "a.wav"
    write_wav(path, np.zeros(16000, dtype=np.float32), sr=16000)
    audio = load_wav_mono_16k(path)
    assert len(audio) == 16000
    # 44.1 kHz stereo GENERATED tone resamples to 16 kHz mono
    # (this used to load the real FLEURS clip; resampling never
    # needed real speech).
    tone = tmp_path / "tone.wav"
    write_tone_wav(tone, duration=7.88, freq=440.0, sample_rate=44100,
                   channels=2)
    audio2 = load_wav_mono_16k(tone)
    assert len(audio2) == pytest.approx(16000 * 7.88, abs=200)
    assert audio2.dtype == np.float32


def test_load_wav_rejects_non_pcm16(tmp_path):
    path = tmp_path / "bad.wav"
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(1)
        w.setframerate(8000)
        w.writeframes(b"\x80" * 8000)
    with pytest.raises(ValueError):
        load_wav_mono_16k(path)


# ---------------------------------------------------------------------------
# Model registry (real catalogue)
# ---------------------------------------------------------------------------

def test_registry_entries_are_verified():
    from engine.voice.model_store import list_models
    models = list_models()
    ids = {m["id"] for m in models}
    assert {"shook-tiny-amharic", "whisper-tiny", "whisper-small",
            "shook-medium-amharic", "saarai-amharic-asr-v3"} <= ids
    for m in models:
        assert m.get("license") or m.get("not_offered_reason"), m["id"]
        assert m.get("size_bytes", 0) > 0, m["id"]
        assert m.get("source_url", "").startswith("https://"), m["id"]
    offered = [m for m in models if m.get("offered", True)]
    assert offered, "at least one model must be offered"
    for m in offered:
        assert m["files"], f"{m['id']} is offered but has no download files"
        for f in m["files"]:
            assert f["url"].startswith("https://huggingface.co/"), f
            assert f["size_bytes"] > 0, f


def test_registry_not_offered_models_have_reasons():
    from engine.voice.model_store import list_models
    for m in list_models():
        if not m.get("offered", True):
            assert m.get("not_offered_reason"), m["id"]


# ---------------------------------------------------------------------------
# Model store with a local test model (NOT a real model)
# ---------------------------------------------------------------------------

@pytest.fixture()
def http_server(tmp_path):
    """Serve two small files as a fake model repo over local HTTP."""
    root = tmp_path / "repo"
    root.mkdir()
    (root / "model.bin").write_bytes(b"FAKE-MODEL-BIN" * 100)
    (root / "config.json").write_bytes(b'{"model_type": "test"}')
    handler = lambda *a, **kw: SimpleHTTPRequestHandler(
        *a, directory=str(root), **kw)
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    yield base
    server.shutdown()
    server.server_close()


@pytest.fixture()
def test_registry(tmp_path, http_server):
    registry = {
        "models": [
            {
                "id": "test-model",
                "name": "Test Model (NOT REAL)",
                "description": "Local test fixture only.",
                "source_url": http_server,
                "license": "MIT",
                "size_bytes": 1500 + 21,
                "size_display": "test",
                "params": "0",
                "format": "ctranslate2",
                "runtime": "test",
                "languages": ["am"],
                "recommended_ram_mb": 16,
                "cpu_compatible": True,
                "quality_notes": "Test fixture.",
                "offered": True,
                "files": [
                    {"filename": "model.bin", "size_bytes": 1400,
                     "url": f"{http_server}/model.bin"},
                    {"filename": "config.json", "size_bytes": 21,
                     "url": f"{http_server}/config.json"},
                ],
            },
            {
                "id": "test-model-not-offered",
                "name": "Not Offered Test Model",
                "description": "Test fixture.",
                "source_url": http_server,
                "license": None,
                "size_bytes": 10,
                "size_display": "test",
                "params": "0",
                "format": "ctranslate2",
                "runtime": "test",
                "languages": ["am"],
                "recommended_ram_mb": 16,
                "cpu_compatible": True,
                "quality_notes": "Test fixture.",
                "offered": False,
                "not_offered_reason": "Test reason.",
                "files": [],
            },
        ]
    }
    path = tmp_path / "registry.json"
    path.write_text(json.dumps(registry), encoding="utf-8")
    return path


@pytest.fixture()
def test_store(tmp_path, test_registry):
    return ModelStore(tmp_path / "models", registry_path=test_registry)


def test_model_store_download_install_select_remove(test_store, tmp_db):
    store = test_store
    assert store.status("test-model") == "not-downloaded"
    with pytest.raises(ModelStoreError):
        store.install("test-model")  # not downloaded yet
    store.download("test-model")
    assert store.status("test-model") == "downloaded"
    assert store.installed_model_path("test-model") is None
    path = store.install("test-model")
    assert store.status("test-model") == "installed"
    assert path.exists() and (path / "model.bin").exists()
    assert (path / "model.bin").read_bytes() == b"FAKE-MODEL-BIN" * 100
    # Select = write the voice_model setting.
    tmp_db.set_setting("voice_model", "test-model")
    assert tmp_db.get_setting("voice_model") == "test-model"
    assert store.remove("test-model") is True
    assert store.status("test-model") == "not-downloaded"
    assert store.remove("test-model") is False


def test_model_store_download_resumes_partial_file(test_store):
    store = test_store
    src = store.source_dir("test-model")
    src.mkdir(parents=True, exist_ok=True)
    full = b"FAKE-MODEL-BIN" * 100
    (src / "model.bin").write_bytes(full[:700])  # half a file
    store.download("test-model")
    assert (src / "model.bin").read_bytes() == full


def test_model_store_refuses_not_offered(test_store):
    with pytest.raises(ModelStoreError, match="not offered"):
        test_store.download("test-model-not-offered")


def test_model_store_unknown_model(test_store):
    with pytest.raises(ModelStoreError):
        test_store.download("no-such-model")
    assert test_store.status("no-such-model") == "not-downloaded"


def test_model_store_download_interrupt_keeps_partial(test_store):
    store = test_store
    stop = threading.Event()
    stop.set()  # interrupted before it starts
    with pytest.raises(ModelStoreError, match="interrupted"):
        store.download("test-model", stop_event=stop)


# ---------------------------------------------------------------------------
# ASR interface + real backend (gated)
# ---------------------------------------------------------------------------

def test_faster_whisper_engine_interface_shape():
    eng = FasterWhisperEngine()
    assert eng.name
    assert eng.is_loaded is False
    assert isinstance(FasterWhisperEngine.is_available(), bool)


def test_faster_whisper_rejects_raw_transformers_dir(tmp_path):
    pytest.importorskip("faster_whisper")
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "model.safetensors").write_bytes(b"x")
    eng = FasterWhisperEngine()
    with pytest.raises(Exception, match="model.bin"):
        eng.load(raw)


def _load_tiny_engine():
    """Load the stock tiny model (auto-download, cached on this VM)."""
    eng = FasterWhisperEngine()
    eng.load("tiny", model_id="whisper-tiny")
    return eng


@pytest.mark.skipif(not FasterWhisperEngine.is_available(),
                    reason="faster-whisper not installed")
def test_real_backend_silence_returns_empty(tmp_path):
    pytest.importorskip("faster_whisper")
    wav = tmp_path / "silence.wav"
    _write_silence_wav(wav, seconds=2.0)
    try:
        eng = _load_tiny_engine()
    except Exception as exc:
        pytest.skip(f"tiny model could not be loaded: {exc}")
    try:
        result = eng.transcribe(wav, language="am")
    finally:
        eng.unload()
    assert result.text.strip() == "", f"silence produced text: {result.text!r}"
    assert result.segments == []


@pytest.mark.skipif(not FasterWhisperEngine.is_available(),
                    reason="faster-whisper not installed")
def test_real_backend_amharic_clip_detects_amharic():
    pytest.importorskip("faster_whisper")
    amharic_clip = _real_amharic_clip()  # fetched if absent; skips offline
    try:
        eng = _load_tiny_engine()
    except Exception as exc:
        pytest.skip(f"tiny model could not be loaded: {exc}")
    try:
        result = eng.transcribe(amharic_clip, language="am")
    finally:
        eng.unload()
    # Stock tiny does NOT write Ethiopic script on this clip (verified:
    # it outputs Latin transliteration) — so assert only what is true:
    # it detects Amharic and returns non-empty text.
    assert result.language == "am"
    assert result.text.strip() != ""
    assert result.segments, "expected at least one finalised segment"


@pytest.mark.skipif(not os.environ.get("GEEZFLOW_SHOOK_CT2_DIR"),
                    reason="set GEEZFLOW_SHOOK_CT2_DIR to a converted "
                           "Shook Tiny CTranslate2 dir to run this test")
def test_real_shook_tiny_amharic_clip():
    """End-to-end: converted Shook Tiny on the real FLEURS Amharic clip.

    Verified 2026-12-05 (see docs/phase5.md §4): output was
    'መናገር ባያስፈንዝግም የሮማንስ ቋንቋን ካወቁ ፖርቹጋለኛ ለመማር ይቀንሎታል'
    against reference 'መናገር ባያስፈልግም ... ይቀልዎታል'. This test pins
    the first word, which was exactly right, rather than the whole
    string (wording near-misses are real model behaviour).
    """
    pytest.importorskip("faster_whisper")
    amharic_clip = _real_amharic_clip()  # fetched if absent; skips offline
    ct2_dir = Path(os.environ["GEEZFLOW_SHOOK_CT2_DIR"])
    assert (ct2_dir / "model.bin").exists()
    eng = FasterWhisperEngine()
    eng.load(ct2_dir, model_id="shook-tiny-amharic")
    try:
        result = eng.transcribe(amharic_clip, language="am")
    finally:
        eng.unload()
    assert result.language == "am"
    assert "መናገር" in result.text, f"unexpected output: {result.text!r}"
    assert "የሮማንስ" in result.text


@pytest.mark.skipif(not os.environ.get("GEEZFLOW_SHOOK_CT2_DIR"),
                    reason="set GEEZFLOW_SHOOK_CT2_DIR to a converted "
                           "Shook Tiny CTranslate2 dir to run this test")
def test_real_shook_tiny_silence_returns_empty(tmp_path):
    pytest.importorskip("faster_whisper")
    ct2_dir = Path(os.environ["GEEZFLOW_SHOOK_CT2_DIR"])
    wav = tmp_path / "silence.wav"
    _write_silence_wav(wav, seconds=2.0)
    eng = FasterWhisperEngine()
    eng.load(ct2_dir, model_id="shook-tiny-amharic")
    try:
        result = eng.transcribe(wav, language="am")
    finally:
        eng.unload()
    assert result.text.strip() == "", (
        "Shook Tiny with VAD filtering must return empty text for silence; "
        f"got {result.text!r}")


# ---------------------------------------------------------------------------
# Voice page (pipeline with the test-double engine + fake capture)
# ---------------------------------------------------------------------------

def _make_installed_store(tmp_path, test_registry):
    """A store whose test-model is installed (fake CT2 dir)."""
    store = ModelStore(tmp_path / "models", registry_path=test_registry)
    store.download("test-model")
    store.install("test-model")
    return store


def _setup_voice_page(window, tmp_db, store, monkeypatch=None, tmp_path=None):
    import ui.voice_typing as vt_mod
    if monkeypatch is not None and tmp_path is not None:
        # Keep test recordings out of the real user-data folder.
        monkeypatch.setattr(
            vt_mod, "data_dir", lambda: Path(tmp_path) / "data")
    page = window.pages["voice_typing"]
    page.store = store
    page.device_list_fn = lambda: [InputDevice(0, "Fake Mic", 1, 16000.0)]
    page.capture_factory = _fake_capture_factory
    page.asr_engine_factory = lambda: _TestDoubleASREngine("ሰላም ዓለም")
    tmp_db.set_setting("voice_model", "test-model")
    page.refresh()
    return page


def test_voice_page_is_real_not_placeholder(window):
    page = window.pages["voice_typing"]
    assert isinstance(page, VoiceTypingPage)
    assert page.text_edit is not None
    assert page.mic_btn is not None


def test_voice_page_no_model_error(window):
    page = window.pages["voice_typing"]
    page.store = ModelStore(page.store.models_dir)  # real registry, nothing installed
    page.refresh()
    window.navigate("voice_typing")
    assert page.model_error_label.isVisible()
    assert "No speech model installed" in page.model_error_label.text()
    assert page.mic_btn.isEnabled() is False


def test_voice_page_no_microphone_error(window):
    page = window.pages["voice_typing"]
    page.device_list_fn = lambda: []
    page.refresh()
    window.navigate("voice_typing")
    assert page.mic_error_label.isVisible()
    assert "No microphone found" in page.mic_error_label.text()
    assert page.mic_btn.isEnabled() is False


def test_voice_page_record_pause_resume_stop_saves(window, tmp_db, tmp_path,
                                                   test_registry, qapp,
                                                   monkeypatch):
    store = _make_installed_store(tmp_path, test_registry)
    page = _setup_voice_page(window, tmp_db, store, monkeypatch, tmp_path)
    assert page.mic_btn.isEnabled()
    page._start_recording()
    assert page.recorder is not None and page.recorder.is_recording
    capture = page.capture
    capture._stream.emit(_sine_chunk())
    assert page.recorder.sample_count == 1024
    page._pause_or_resume()
    assert page.recorder.is_paused
    capture._stream.emit(_sine_chunk())
    assert page.recorder.sample_count == 1024  # paused: dropped
    page._pause_or_resume()
    capture._stream.emit(_sine_chunk())
    assert page.recorder.sample_count == 2048
    page._stop_recording()
    assert _wait_until(lambda: page._worker is None, 10000), \
        "transcription worker did not finish"
    assert page.text_edit.toPlainText() == "ሰላም ዓለም"
    rows = tmp_db.list_transcriptions()
    assert len(rows) == 1
    full_row = tmp_db.get_transcription(rows[0]["id"])
    assert full_row["transcript"] == "ሰላም ዓለም"
    assert rows[0]["model"] == "test-model"
    assert rows[0]["status"] == "done"
    assert rows[0]["source_path"].endswith(".wav")
    assert Path(rows[0]["source_path"]).exists(), "recording must be kept"
    # Dashboard recents show the transcription.
    window.pages["home"].refresh()
    assert window.pages["home"].trans_list.count() == 1


def test_voice_page_cancel_discards(window, tmp_db, tmp_path, test_registry,
                                    monkeypatch):
    store = _make_installed_store(tmp_path, test_registry)
    page = _setup_voice_page(window, tmp_db, store, monkeypatch, tmp_path)
    page._start_recording()
    page.capture._stream.emit(_sine_chunk())
    page._cancel_recording()
    assert page.recorder is None
    assert tmp_db.list_transcriptions() == []
    # No recording file was written (files are written on Stop only).
    assert page._last_wav is None


def test_voice_page_insert_and_copy(window, tmp_db, tmp_path, test_registry, qapp):
    store = _make_installed_store(tmp_path, test_registry)
    page = _setup_voice_page(window, tmp_db, store)
    page.text_edit.setPlainText("ሰላም ዓለም")
    page._update_buttons()
    inserted = []
    page.on_insert_text = inserted.append
    page._insert_into_document()
    assert inserted == ["ሰላም ዓለም"]
    page._copy_text()
    assert QApplication.clipboard().text() == "ሰላም ዓለም"
    # Insert through the main window lands in the editor at the cursor.
    window.insert_voice_text("ሰላም ዓለም")
    assert window.current_page_id() == "quick_typing"
    assert "ሰላም ዓለም" in window.pages["quick_typing"].editor.toPlainText()


def test_voice_page_transcription_failure_keeps_recording_and_retries(
        window, tmp_db, tmp_path, test_registry, monkeypatch):
    store = _make_installed_store(tmp_path, test_registry)
    page = _setup_voice_page(window, tmp_db, store, monkeypatch, tmp_path)
    page.asr_engine_factory = lambda: _TestDoubleASREngine(fail=True)
    page._start_recording()
    page.capture._stream.emit(_sine_chunk())
    page._stop_recording()
    assert _wait_until(lambda: page._worker is None, 10000)
    assert "kept" in page.status_label.text()
    assert page._last_wav is not None and page._last_wav.exists()
    assert tmp_db.list_transcriptions() == []
    assert page.retry_btn.isEnabled()
    # Retry with a working engine recovers the same recording.
    page.asr_engine_factory = lambda: _TestDoubleASREngine("ሰላም ዓለም")
    page._retry_transcription()
    assert _wait_until(lambda: page._worker is None, 10000)
    assert page.text_edit.toPlainText() == "ሰላም ዓለም"
    assert len(tmp_db.list_transcriptions()) == 1


def test_voice_page_mic_test_level_meter(window, tmp_db, tmp_path, test_registry):
    store = _make_installed_store(tmp_path, test_registry)
    page = _setup_voice_page(window, tmp_db, store)
    page.test_mic_btn.setChecked(True)
    assert page.recorder is not None and page.recorder.is_recording
    page.capture._stream.emit(_sine_chunk(amp=0.5))
    page._poll_recording()
    assert page.level_bar.value() > 0
    page.test_mic_btn.setChecked(False)
    assert page.recorder is None
    assert page.level_bar.value() == 0


# ---------------------------------------------------------------------------
# Model manager page
# ---------------------------------------------------------------------------

def test_model_manager_page_lists_registry_and_blocks_not_offered(
        window, tmp_path, test_registry):
    store = ModelStore(tmp_path / "models", registry_path=test_registry)
    page = ModelManagerPage(window.db, "en", store=store)
    page.show()
    assert page.list_widget.count() == 2
    assert "Test Model (NOT REAL)" in page.list_widget.item(0).text()
    assert "NOT OFFERED" in page.list_widget.item(1).text()
    item = page.list_widget.item(1)
    from PySide6.QtCore import Qt as _Qt
    assert not (item.flags() & _Qt.ItemIsSelectable)


def test_model_manager_download_install_select_remove(
        window, tmp_db, tmp_path, test_registry, qapp):
    store = ModelStore(tmp_path / "models", registry_path=test_registry)
    page = ModelManagerPage(tmp_db, "en",
                            on_setting_change=lambda k, v: tmp_db.set_setting(k, v),
                            store=store)
    page.show()
    page.list_widget.setCurrentRow(0)
    assert page.download_btn.isEnabled()
    page._download_selected()
    assert _wait_until(
        lambda: page._worker is None, 15000), "download worker did not finish"
    assert store.status("test-model") == "downloaded"
    assert page.install_btn.isEnabled()
    page._install_selected()
    assert _wait_until(
        lambda: page._worker is None, 15000), "install worker did not finish"
    assert store.status("test-model") == "installed"
    assert page.select_btn.isEnabled()
    page._select_selected()
    assert tmp_db.get_setting("voice_model") == "test-model"
    page.confirm_handler = lambda title, text: True
    assert page.remove_btn.isEnabled()
    page._remove_selected()
    assert store.status("test-model") == "not-downloaded"
    assert tmp_db.get_setting("voice_model") == ""


def test_model_manager_page_is_real_not_placeholder(window):
    page = window.pages["ai_models"]
    assert isinstance(page, ModelManagerPage)
    assert page.list_widget.count() >= 5  # the real registry entries
    names = [page.list_widget.item(i).text()
             for i in range(page.list_widget.count())]
    assert any("Shook Tiny" in n for n in names)
    assert any("NOT OFFERED" in n for n in names)


# ---------------------------------------------------------------------------
# Database: transcriptions
# ---------------------------------------------------------------------------

def test_create_transcription_round_trip(tmp_db):
    tid = tmp_db.create_transcription(
        "Voice note", source_path="/tmp/x.wav", transcript="ሰላም",
        model="shook-tiny-amharic", status="done")
    row = tmp_db.get_transcription(tid)
    assert row["transcript"] == "ሰላም"
    assert row["model"] == "shook-tiny-amharic"
    assert tmp_db.list_transcriptions()[0]["title"] == "Voice note"
