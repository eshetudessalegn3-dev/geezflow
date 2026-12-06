"""Voice Typing workspace (Phase 5).

Speak into the microphone and get editable text, using a free local
speech model. The flow is deliberately boring and honest:

1. Pick a microphone (real input devices only — if there are none,
   the page says so and the mic button stays disabled; it never
   invents a device).
2. Press the big microphone button to record. Pause really pauses
   capture; Stop finalises the recording and transcribes it in a
   background thread; Cancel discards it.
3. Transcription appends *finalised* segments to the text area as
   the engine produces them — unstable partials are never inserted.
   The text stays editable.
4. Insert puts the text into the active document at the cursor
   (via the ``on_insert_text`` callback wired by the main window);
   Copy copies it; the result is saved to the transcriptions
   history and shows on the History page / dashboard recents.

Graceful failures, all shown in plain language on the page:
* no microphone / microphone cannot be opened (incl. permission
  denied) — recording does not start;
* no model installed — a clear message with a button to the model
  manager;
* transcription fails — the recording file is kept, its path is
  shown, and Retry re-runs transcription on the same file;
* silence / no speech — the result is empty text, honestly, with
  VAD filtering (verified: without VAD the model hallucinated
  repeated words on silence; see docs/phase5.md §4).

Recordings are saved under the user-data folder
(``recordings/voice-YYYYMMDD-HHMMSS.wav``) and are never deleted
except by Cancel before Stop. No audio leaves the machine.
"""

from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.configuration import data_dir, models_dir
from database.database import Database
from engine.voice.asr import FasterWhisperEngine
from engine.voice.audio import TARGET_SR, write_wav
from engine.voice.model_store import ModelStore
from engine.voice.recorder import (
    Recorder,
    RecorderError,
    SoundDeviceCapture,
    list_input_devices,
)
from ui.i18n import tr


class _TranscribeWorker(QThread):
    """Background transcription: loads the model, streams finalised
    segments, unloads the model, all off the UI thread."""

    segment_ready = Signal(str)        # one finalised segment's text
    finished_ok = Signal(str)          # full text
    failed = Signal(str)               # error message

    def __init__(self, model_path, model_id: str, wav_path,
                 language: str = "am", engine_factory=None, parent=None):
        super().__init__(parent)
        self.model_path = Path(model_path)
        self.model_id = model_id
        self.wav_path = Path(wav_path)
        self.language = language
        self.engine_factory = engine_factory or FasterWhisperEngine

    def run(self):  # noqa: N802 - Qt naming
        engine = None
        try:
            engine = self.engine_factory()
            engine.load(self.model_path, model_id=self.model_id)
            full = []
            for seg in engine.transcribe_segments(
                    self.wav_path, language=self.language):
                full.append(seg.text)
                self.segment_ready.emit(seg.text)
            self.finished_ok.emit("".join(full))
        except Exception as exc:
            self.failed.emit(str(exc))
        finally:
            if engine is not None:
                try:
                    engine.unload()
                except Exception:
                    pass


class VoiceTypingPage(QWidget):
    """Voice typing workspace (replaces the Phase 5 placeholder)."""

    def __init__(self, db: Database, lang: str = "en",
                 on_insert_text=None, on_open_models=None, parent=None,
                 store=None):
        super().__init__(parent)
        self.db = db
        self.lang = lang
        self.on_insert_text = on_insert_text
        self.on_open_models = on_open_models
        self.store = store or ModelStore(models_dir())
        # Test seams (overridden by tests; real defaults in refresh()):
        self.device_list_fn = list_input_devices
        self.asr_engine_factory = FasterWhisperEngine
        self.recorder_factory = Recorder
        self.capture_factory = SoundDeviceCapture
        self.recorder: Recorder | None = None
        self.capture: SoundDeviceCapture | None = None
        self._worker: _TranscribeWorker | None = None
        self._last_wav: Path | None = None
        self._last_model_id = ""
        self._testing_mic = False
        self._devices: list = []
        self._build_ui()
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(100)
        # Phase 8: do NOT enumerate microphones here. Listing devices
        # imports sounddevice / initialises PortAudio, which is slow
        # and must not happen at app startup — the main window builds
        # every page eagerly. Devices are enumerated in refresh(),
        # which the main window calls when the user opens this page
        # (and the Refresh button calls it too).
        self._refresh_models()
        self._update_buttons()
        self._poll_timer.timeout.connect(self._poll_recording)
        self.retranslate(lang)

    # -- construction ---------------------------------------------------
    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 24, 28, 28)
        outer.setSpacing(12)

        self.title_label = QLabel()
        self.title_label.setObjectName("heading")
        outer.addWidget(self.title_label)

        # Microphone row
        mic_row = QHBoxLayout()
        self.mic_label = QLabel("Microphone:")
        mic_row.addWidget(self.mic_label)
        self.mic_combo = QComboBox()
        self.mic_combo.setMinimumWidth(260)
        mic_row.addWidget(self.mic_combo, 1)
        self.refresh_mics_btn = QPushButton("Refresh")
        self.refresh_mics_btn.clicked.connect(self.refresh)
        mic_row.addWidget(self.refresh_mics_btn)
        self.test_mic_btn = QPushButton("Test microphone")
        self.test_mic_btn.setCheckable(True)
        self.test_mic_btn.toggled.connect(self._toggle_mic_test)
        mic_row.addWidget(self.test_mic_btn)
        outer.addLayout(mic_row)

        self.mic_error_label = QLabel()
        self.mic_error_label.setObjectName("muted")
        self.mic_error_label.setWordWrap(True)
        outer.addWidget(self.mic_error_label)

        # Model + language row
        model_row = QHBoxLayout()
        self.model_label = QLabel("Model:")
        model_row.addWidget(self.model_label)
        self.model_combo = QComboBox()
        self.model_combo.setMinimumWidth(260)
        model_row.addWidget(self.model_combo, 1)
        self.lang_label = QLabel("Language:")
        model_row.addWidget(self.lang_label)
        self.lang_combo = QComboBox()
        self.lang_combo.addItem("Amharic (am)", "am")
        self.lang_combo.addItem("English (en)", "en")
        saved_lang = self.db.get_setting("voice_language", "am")
        idx = self.lang_combo.findData(saved_lang)
        if idx >= 0:
            self.lang_combo.setCurrentIndex(idx)
        self.lang_combo.currentIndexChanged.connect(self._language_picked)
        model_row.addWidget(self.lang_combo)
        self.open_models_btn = QPushButton("Manage models…")
        self.open_models_btn.clicked.connect(self._open_models)
        model_row.addWidget(self.open_models_btn)
        outer.addLayout(model_row)

        self.model_error_label = QLabel()
        self.model_error_label.setObjectName("muted")
        self.model_error_label.setWordWrap(True)
        outer.addWidget(self.model_error_label)

        # Big mic button + status
        mid = QHBoxLayout()
        self.mic_btn = QPushButton("🎤  Start recording")
        self.mic_btn.setMinimumHeight(64)
        self.mic_btn.setMinimumWidth(260)
        self.mic_btn.clicked.connect(self._mic_button_clicked)
        mid.addWidget(self.mic_btn)
        status_col = QVBoxLayout()
        self.status_label = QLabel("Ready.")
        self.status_label.setWordWrap(True)
        status_col.addWidget(self.status_label)
        self.elapsed_label = QLabel("00:00")
        status_col.addWidget(self.elapsed_label)
        mid.addLayout(status_col, 1)
        outer.addLayout(mid)

        # Level meter
        level_row = QHBoxLayout()
        self.level_label = QLabel("Level:")
        level_row.addWidget(self.level_label)
        self.level_bar = QProgressBar()
        self.level_bar.setRange(0, 100)
        self.level_bar.setValue(0)
        self.level_bar.setTextVisible(False)
        level_row.addWidget(self.level_bar, 1)
        outer.addLayout(level_row)

        # Recognised text
        self.text_label = QLabel("Recognised text (editable):")
        outer.addWidget(self.text_label)
        self.text_edit = QPlainTextEdit()
        self.text_edit.setPlaceholderText(
            "Your speech will appear here as finalised text. You can edit it.")
        outer.addWidget(self.text_edit, 1)

        # Action buttons
        btns = QHBoxLayout()
        self.pause_btn = QPushButton("Pause")
        self.pause_btn.clicked.connect(self._pause_or_resume)
        btns.addWidget(self.pause_btn)
        self.stop_btn = QPushButton("Stop & transcribe")
        self.stop_btn.clicked.connect(self._stop_recording)
        btns.addWidget(self.stop_btn)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(self._cancel_recording)
        btns.addWidget(self.cancel_btn)
        self.retry_btn = QPushButton("Retry transcription")
        self.retry_btn.clicked.connect(self._retry_transcription)
        btns.addWidget(self.retry_btn)
        self.insert_btn = QPushButton("Insert into document")
        self.insert_btn.clicked.connect(self._insert_into_document)
        btns.addWidget(self.insert_btn)
        self.copy_btn = QPushButton("Copy")
        self.copy_btn.clicked.connect(self._copy_text)
        btns.addWidget(self.copy_btn)
        btns.addStretch(1)
        outer.addLayout(btns)

    # -- state ------------------------------------------------------------
    def refresh(self) -> None:
        """Re-read microphones + installed models (called on navigate)."""
        self._refresh_devices()
        self._refresh_models()
        self._update_buttons()

    def _refresh_devices(self) -> None:
        try:
            devices = self.device_list_fn()
        except Exception:
            devices = []
        self._devices = devices
        self.mic_combo.blockSignals(True)
        self.mic_combo.clear()
        for dev in devices:
            self.mic_combo.addItem(str(dev), dev.index)
        self.mic_combo.blockSignals(False)
        if not devices:
            self.mic_error_label.setText(
                "No microphone found. Connect a microphone and press "
                "Refresh. (On this machine sounddevice also needs the "
                "system PortAudio library; on Windows it ships with the app.)")
            self.mic_error_label.setVisible(True)
        else:
            self.mic_error_label.setVisible(False)

    def _refresh_models(self) -> None:
        from engine.voice.model_store import list_models as _list
        installed = []
        for entry in _list(self.store.registry_path):
            if self.store.status(entry["id"]) == "installed":
                installed.append(entry)
        self._installed_models = installed
        active = self.db.get_setting("voice_model", "") or ""
        self.model_combo.blockSignals(True)
        self.model_combo.clear()
        for entry in installed:
            self.model_combo.addItem(entry["name"], entry["id"])
        idx = self.model_combo.findData(active)
        if idx >= 0:
            self.model_combo.setCurrentIndex(idx)
        self.model_combo.blockSignals(False)
        if not installed:
            self.model_error_label.setText(
                "No speech model installed. Open the model manager to "
                "download a free model first — voice typing cannot run "
                "without one.")
            self.model_error_label.setVisible(True)
        else:
            self.model_error_label.setVisible(False)

    def active_model_id(self) -> str:
        return self.model_combo.currentData() or ""

    def _language_picked(self, _index: int) -> None:
        self.db.set_setting("voice_language", self.lang_combo.currentData())

    def _open_models(self) -> None:
        if self.on_open_models:
            self.on_open_models()

    def _set_status(self, text: str) -> None:
        self.status_label.setText(text)

    def _update_buttons(self) -> None:
        rec = self.recorder
        recording = rec is not None and rec.state in ("recording", "paused")
        transcribing = self._worker is not None and self._worker.isRunning()
        has_text = bool(self.text_edit.toPlainText().strip())
        has_devices = bool(getattr(self, "_devices", []))
        has_model = bool(getattr(self, "_installed_models", []))
        self.mic_btn.setEnabled(
            has_devices and has_model and not transcribing
            and (rec is None or rec.state in ("idle", "stopped")))
        if rec is not None and rec.state == "recording":
            self.mic_btn.setText("●  Recording… (press Stop to finish)")
        elif rec is not None and rec.state == "paused":
            self.mic_btn.setText("⏸  Paused (press Stop to finish)")
        else:
            self.mic_btn.setText("🎤  Start recording")
        self.pause_btn.setEnabled(recording)
        self.pause_btn.setText(
            "Resume" if rec is not None and rec.state == "paused" else "Pause")
        self.stop_btn.setEnabled(recording)
        self.cancel_btn.setEnabled(recording)
        self.retry_btn.setEnabled(
            self._last_wav is not None and not recording and not transcribing)
        self.insert_btn.setEnabled(has_text and not transcribing)
        self.copy_btn.setEnabled(has_text)
        self.test_mic_btn.setEnabled(
            has_devices and (not recording or self._testing_mic))

    # -- microphone test ----------------------------------------------------
    def _toggle_mic_test(self, checked: bool) -> None:
        if checked:
            self._start_mic_test()
        else:
            self._stop_mic_test()

    def _start_mic_test(self) -> None:
        if not self._devices:
            self.test_mic_btn.setChecked(False)
            return
        device = self.mic_combo.currentData()
        try:
            self.recorder = self.recorder_factory()
            self.recorder.start()
            self.capture = self.capture_factory(self.recorder, device=device)
            self.capture.start()
            self._testing_mic = True
            self._poll_timer.start()
            self._set_status("Testing microphone — speak and watch the level meter.")
        except RecorderError as exc:
            self.recorder = None
            self.capture = None
            self.test_mic_btn.setChecked(False)
            self._set_status(f"Microphone test failed: {exc}")
        self._update_buttons()

    def _stop_mic_test(self) -> None:
        self._testing_mic = False
        if self.capture is not None:
            self.capture.stop()
            self.capture = None
        if self.recorder is not None:
            try:
                self.recorder.cancel()
            except RecorderError:
                pass
            self.recorder = None
        self._poll_timer.stop()
        self.level_bar.setValue(0)
        self._set_status("Microphone test stopped.")
        self._update_buttons()

    # -- recording -------------------------------------------------------------
    def _mic_button_clicked(self) -> None:
        if self.recorder is not None and self.recorder.state in ("recording", "paused"):
            self._stop_recording()
        else:
            self._start_recording()

    def _start_recording(self) -> None:
        if not self._devices:
            self._set_status("Cannot record: no microphone found.")
            return
        if not self._installed_models:
            self._set_status("Cannot record: no speech model installed.")
            return
        if self._testing_mic:
            self._stop_mic_test()
            self.test_mic_btn.setChecked(False)
        device = self.mic_combo.currentData()
        try:
            self.recorder = self.recorder_factory()
            self.recorder.start()
            self.capture = self.capture_factory(self.recorder, device=device)
            self.capture.start()
        except RecorderError as exc:
            self.recorder = None
            self.capture = None
            self._set_status(f"Could not start recording: {exc}")
            self._update_buttons()
            return
        self.text_edit.setPlainText("")
        self._last_wav = None
        self._set_status("Recording… speak now. Pause pauses capture; "
                         "Stop transcribes what you said.")
        self._poll_timer.start()
        self._update_buttons()

    def _poll_recording(self) -> None:
        if self.recorder is None:
            return
        self.level_bar.setValue(int(min(1.0, self.recorder.level) * 100))
        secs = int(self.recorder.elapsed)
        self.elapsed_label.setText(f"{secs // 60:02d}:{secs % 60:02d}")

    def _pause_or_resume(self) -> None:
        if self.recorder is None:
            return
        try:
            if self.recorder.state == "recording":
                self.recorder.pause()
                self._set_status("Paused — capture is paused, not just muted.")
            elif self.recorder.state == "paused":
                self.recorder.resume()
                self._set_status("Recording…")
        except RecorderError as exc:
            self._set_status(f"Could not pause/resume: {exc}")
        self._update_buttons()

    def _stop_recording(self) -> None:
        if self.recorder is None:
            return
        if self.capture is not None:
            self.capture.stop()
            self.capture = None
        self._poll_timer.stop()
        self.level_bar.setValue(0)
        try:
            samples = self.recorder.stop()
        except RecorderError as exc:
            self._set_status(f"Could not stop recording: {exc}")
            self.recorder = None
            self._update_buttons()
            return
        self.recorder = None
        if len(samples) == 0:
            self._set_status("Nothing was recorded (no audio captured).")
            self._update_buttons()
            return
        # Preserve the recording before transcribing it.
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        rec_dir = data_dir() / "recordings"
        wav_path = rec_dir / f"voice-{stamp}.wav"
        write_wav(wav_path, samples, TARGET_SR)
        self._last_wav = wav_path
        self._last_model_id = self.active_model_id()
        self._run_transcription(wav_path, self._last_model_id)
        self._update_buttons()

    def _cancel_recording(self) -> None:
        if self.recorder is None:
            return
        if self.capture is not None:
            self.capture.stop()
            self.capture = None
        self._poll_timer.stop()
        self.level_bar.setValue(0)
        try:
            self.recorder.cancel()
        except RecorderError:
            pass
        self.recorder = None
        # Nothing was written to disk yet (files are written on Stop),
        # so cancel truly discards the recording.
        self._set_status("Recording cancelled — nothing was saved.")
        self._update_buttons()

    # -- transcription ---------------------------------------------------------
    def _run_transcription(self, wav_path: Path, model_id: str) -> None:
        model_path = self.store.installed_model_path(model_id)
        if model_path is None:
            self._set_status(
                f"Model '{model_id}' is no longer installed. Open the "
                "model manager and install it again.")
            return
        self.text_edit.setPlainText("")
        self._set_status("Transcribing… (the model loads only now, "
                         "and unloads when done)")
        worker = _TranscribeWorker(
            model_path, model_id, wav_path,
            language=self.lang_combo.currentData() or "am",
            engine_factory=self.asr_engine_factory, parent=self)
        worker.segment_ready.connect(self._on_segment)
        worker.finished_ok.connect(self._on_transcribed)
        worker.failed.connect(self._on_transcribe_failed)
        worker.finished.connect(self._on_worker_finished)
        self._worker = worker
        self._update_buttons()
        worker.start()

    def _on_segment(self, text: str) -> None:
        # Finalised segments only: append, never revise earlier text.
        cursor = self.text_edit.textCursor()
        cursor.movePosition(QTextCursor.End)
        self.text_edit.setTextCursor(cursor)
        self.text_edit.insertPlainText(text)

    def _on_transcribed(self, text: str) -> None:
        text = self.text_edit.toPlainText()
        if text.strip():
            title = (text.strip().split("\n")[0][:60] or "Voice typing")
            self.db.create_transcription(
                title=title,
                source_path=str(self._last_wav or ""),
                transcript=text, model=self._last_model_id, status="done")
            # Phase 8 (privacy): the activity log records the event,
            # never document/transcript text — the title above is
            # the transcription record itself, not the log. Log only
            # the model and the word count.
            self.db.log_activity(
                "Voice typing transcribed",
                f"{self._last_model_id}: {len(text.split())} words")
            self._set_status(
                f"Done — {len(text.split())} words. Saved to History.")
        else:
            self._set_status(
                "Done — no speech was recognised (silence or unintelligible "
                "audio). Nothing was invented; the recording was kept at "
                f"{self._last_wav}.")
        self._update_buttons()

    def _on_transcribe_failed(self, message: str) -> None:
        self._set_status(
            f"Transcription failed: {message} The recording was kept at "
            f"{self._last_wav} — press Retry transcription to try again.")

    def _on_worker_finished(self) -> None:
        self._worker = None
        self._update_buttons()

    def _retry_transcription(self) -> None:
        if self._last_wav is None or not self._last_wav.exists():
            self._set_status("Nothing to retry — the recording is gone.")
            return
        model_id = self._last_model_id or self.active_model_id()
        self._run_transcription(self._last_wav, model_id)

    # -- output ------------------------------------------------------------------
    def _insert_into_document(self) -> None:
        text = self.text_edit.toPlainText()
        if not text.strip():
            return
        if self.on_insert_text:
            self.on_insert_text(text)
            self._set_status("Inserted into the active document at the cursor.")

    def _copy_text(self) -> None:
        text = self.text_edit.toPlainText()
        if text:
            QApplication.clipboard().setText(text)
            self._set_status("Copied to the clipboard.")

    def retranslate(self, lang: str) -> None:
        self.lang = lang
        self.title_label.setText(tr(lang, "nav_voice_typing"))
