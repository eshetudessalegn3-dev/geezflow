"""Transcription workspace (Phase 6): long-form audio -> editable,
timestamped transcript.

Built on the Phase 5 ASR engine. The flow:

1. Import an audio file (file picker or drag-drop): WAV, MP3, M4A,
   FLAC, OGG and other FFmpeg-supported formats (decoded by PyAV
   18.1.1 — see docs/phase6.md §1). File info (name, duration,
   format) is shown; a project row is created at once.
2. Press Start: the file is transcribed chunk by chunk (30 s chunks,
   5 s overlap) in a background thread; the UI stays responsive.
   Progress bar + status show the chunk count. Pause pauses *between*
   chunks; Cancel stops cleanly and keeps every finished chunk.
3. Each finished chunk is saved to the database immediately, so
   reopening the project later and pressing Start resumes from the
   first unfinished chunk instead of starting over.
4. The transcript is segments with timestamps: click a segment to
   jump playback to that time, edit its text in place, search and
   replace across segments, or edit the whole transcript as one
   segment per line and apply it back.
5. Export TXT / DOCX / SRT / VTT / JSON, copy to the clipboard, or
   insert into the Quick Typing editor.

Playback streams a temporary 16 kHz mono WAV cache (decoded once on
first Play) in small blocks — RAM stays flat however long the file
is; the cost is one temp file per project (~32 KB/s of audio).

Faithful output, as everywhere in GeezFlow: the ASR text is used
verbatim. Edits are the user's own and are stored in the segments;
nothing is auto-corrected, and a failed chunk keeps its time range
on record instead of being silently dropped.
"""

import json
import tempfile
import threading
from pathlib import Path

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSlider,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.configuration import (
    is_low_memory,
    models_dir,
    playback_cache_max_seconds,
)
from database.database import Database
from engine.dictionary import PersonalDictionary, find_correction_suggestions
from engine.transcription.audio_import import (
    AudioImportError,
    decode_to_wav,
    format_duration,
    probe_audio,
    SUPPORTED_SUFFIXES,
)
from engine.transcription.exports import EXPORT_FORMATS, export_transcript
from engine.transcription.pipeline import ChunkedTranscriber
from engine.transcription.playback import AudioPlayer, PlaybackError
from engine.transcription.project import ChunkState, TranscriptionProject
from engine.voice.asr import FasterWhisperEngine, TranscriptionSegment
from engine.voice.model_store import ModelStore
from ui.i18n import tr


def _chunk_state_to_dict(state: ChunkState) -> dict:
    return {
        "index": state.index,
        "start": state.start,
        "end": state.end,
        "status": state.status,
        "segments": [{"start": s.start, "end": s.end, "text": s.text}
                     for s in state.segments],
        "error": state.error,
    }


def _chunk_state_from_dict(data: dict) -> ChunkState:
    return ChunkState(
        index=int(data["index"]),
        start=float(data["start"]),
        end=float(data["end"]),
        status=data["status"],
        segments=[TranscriptionSegment(
            start=float(s["start"]), end=float(s["end"]),
            text=str(s["text"])) for s in data.get("segments", [])],
        error=data.get("error", "") or "",
    )


class _TranscribeWorker(QThread):
    """Background chunked transcription (model loads/unloads here)."""

    progress = Signal(int, int)       # done_chunks, total_chunks
    chunk_done = Signal(dict)         # one finished/failed chunk
    finished = Signal(dict)           # {"status","failed","error"}

    def __init__(self, project: TranscriptionProject, engine_factory,
                 model_path, model_id: str, language: str = "am",
                 parent=None, keep_loaded: bool = False):
        super().__init__(parent)
        self.project = project
        self.engine_factory = engine_factory
        self.model_path = model_path
        self.model_id = model_id
        self.language = language
        self.stop_event = threading.Event()
        self.pause_event = threading.Event()
        self.keep_loaded = keep_loaded
        self.transcriber: ChunkedTranscriber | None = None

    def run(self):  # noqa: N802 - Qt naming
        transcriber = ChunkedTranscriber(
            self.project.source_path,
            engine_factory=self.engine_factory,
            model_path=self.model_path,
            model_id=self.model_id,
            language=self.language,
            chunk_seconds=self.project.chunk_seconds,
            overlap_seconds=self.project.overlap_seconds,
            existing_states=list(self.project.chunks),
            progress_cb=lambda d, t: self.progress.emit(d, t),
            chunk_done_cb=lambda s: self.chunk_done.emit(
                _chunk_state_to_dict(s)),
            stop_event=self.stop_event,
            pause_event=self.pause_event,
            keep_loaded=self.keep_loaded)
        self.transcriber = transcriber
        result = transcriber.run()
        self.finished.emit({
            "status": result["status"],
            "failed": [_chunk_state_to_dict(s)
                       for s in result["failed_chunks"]],
            "error": result["error"],
        })

    def cancel(self) -> None:
        self.stop_event.set()

    def set_paused(self, paused: bool) -> None:
        if paused:
            self.pause_event.set()
        else:
            self.pause_event.clear()


class TranscriptionPage(QWidget):
    """Long-form transcription workspace (replaces the Phase 6 placeholder)."""

    def __init__(self, db: Database, lang: str = "en",
                 on_insert_text=None, on_open_models=None, parent=None,
                 store=None, engine_factory=None, player_factory=None):
        super().__init__(parent)
        self.db = db
        self.lang = lang
        self.on_insert_text = on_insert_text
        self.on_open_models = on_open_models
        self.store = store or ModelStore(models_dir())
        self.engine_factory = engine_factory or FasterWhisperEngine
        self.player = AudioPlayer(stream_factory=player_factory)
        self.project: TranscriptionProject | None = None
        # Phase 8: the ASR engine kept loaded between runs in normal
        # mode (so a Resume / second run skips the model load). None
        # in Low-memory mode — the engine is unloaded after every
        # run and evicted here the moment the mode is turned on
        # (see refresh()).
        self._cached_engine = None
        self._worker: _TranscribeWorker | None = None
        self._segments: list[TranscriptionSegment] = []  # merged, shown
        # (chunk_index, segment_index) for each row of the segments table.
        self._segment_owner: list[tuple[int, int]] = []
        # Phase 7: dictionary correction suggestions for the current
        # transcript. Each dict: row, start, end, wrong, correct,
        # context, chunk_index, seg_index. Nothing is applied until
        # the user accepts it; rejected suggestions stay rejected
        # until the next check.
        self.dictionary = PersonalDictionary(db)
        self._dict_suggestions: list[dict] = []
        self._dict_rejected: set[tuple[int, str, str]] = set()
        self._cache_tmp = tempfile.TemporaryDirectory(prefix="geezflow-playback-")
        self._cache_wav: Path | None = None
        self._build_ui()
        self._play_timer = QTimer(self)
        self._play_timer.setInterval(200)
        self._play_timer.timeout.connect(self._poll_playback)
        self.setAcceptDrops(True)
        self.refresh()
        self.retranslate(lang)

    # -- construction ---------------------------------------------------
    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 24, 28, 28)
        outer.setSpacing(10)

        self.title_label = QLabel()
        self.title_label.setObjectName("heading")
        outer.addWidget(self.title_label)

        # Import row
        file_row = QHBoxLayout()
        self.import_btn = QPushButton("Import audio…")
        self.import_btn.clicked.connect(self._import_dialog)
        file_row.addWidget(self.import_btn)
        self.file_label = QLabel("No audio file imported yet.")
        self.file_label.setWordWrap(True)
        file_row.addWidget(self.file_label, 1)
        outer.addLayout(file_row)

        # Saved projects
        self.projects_label = QLabel("Saved transcription projects:")
        outer.addWidget(self.projects_label)
        self.projects_list = QListWidget()
        self.projects_list.setMaximumHeight(90)
        self.projects_list.itemClicked.connect(self._open_project_item)
        outer.addWidget(self.projects_list)
        proj_btns = QHBoxLayout()
        self.delete_btn = QPushButton("Delete selected project")
        self.delete_btn.clicked.connect(self._delete_project)
        proj_btns.addWidget(self.delete_btn)
        proj_btns.addStretch(1)
        outer.addLayout(proj_btns)

        # Model + language row
        model_row = QHBoxLayout()
        self.model_label = QLabel("Model:")
        model_row.addWidget(self.model_label)
        self.model_combo = QComboBox()
        self.model_combo.setMinimumWidth(240)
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

        # Transcription controls + progress
        ctrl_row = QHBoxLayout()
        self.start_btn = QPushButton("Start transcription")
        self.start_btn.clicked.connect(self._start_transcription)
        ctrl_row.addWidget(self.start_btn)
        self.pause_btn = QPushButton("Pause")
        self.pause_btn.setCheckable(True)
        self.pause_btn.toggled.connect(self._pause_toggled)
        ctrl_row.addWidget(self.pause_btn)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(self._cancel_transcription)
        ctrl_row.addWidget(self.cancel_btn)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        ctrl_row.addWidget(self.progress_bar, 1)
        outer.addLayout(ctrl_row)

        self.status_label = QLabel("Ready.")
        self.status_label.setWordWrap(True)
        outer.addWidget(self.status_label)

        # Playback row
        play_row = QHBoxLayout()
        self.play_btn = QPushButton("▶  Play")
        self.play_btn.clicked.connect(self._play_pause)
        play_row.addWidget(self.play_btn)
        self.seek_slider = QSlider(Qt.Horizontal)
        self.seek_slider.setRange(0, 0)
        self.seek_slider.sliderMoved.connect(self._seek_slider_moved)
        play_row.addWidget(self.seek_slider, 1)
        self.time_label = QLabel("00:00 / 00:00")
        play_row.addWidget(self.time_label)
        outer.addLayout(play_row)

        # Segments table (click a row to jump playback there)
        self.segments_label = QLabel("Transcript segments (click a row to jump playback there; text is editable):")
        outer.addWidget(self.segments_label)
        self.segments_table = QTableWidget(0, 3)
        self.segments_table.setHorizontalHeaderLabels(
            ["Start", "End", "Text"])
        self.segments_table.setColumnWidth(0, 70)
        self.segments_table.setColumnWidth(1, 70)
        self.segments_table.horizontalHeader().setStretchLastSection(True)
        self.segments_table.cellClicked.connect(self._segment_clicked)
        self.segments_table.cellChanged.connect(self._segment_text_edited)
        outer.addWidget(self.segments_table, 1)

        # Whole-transcript paragraph editing
        self.transcript_label = QLabel(
            "Full transcript (one segment per line — edit, then Apply edits):")
        outer.addWidget(self.transcript_label)
        self.transcript_edit = QPlainTextEdit()
        self.transcript_edit.setMaximumHeight(110)
        outer.addWidget(self.transcript_edit)
        apply_row = QHBoxLayout()
        self.apply_btn = QPushButton("Apply edits")
        self.apply_btn.clicked.connect(self._apply_text_edits)
        apply_row.addWidget(self.apply_btn)
        apply_row.addStretch(1)
        outer.addLayout(apply_row)

        # Search & replace
        search_row = QHBoxLayout()
        self.find_edit = QComboBox()
        self.find_edit.setEditable(True)
        self.find_edit.setMinimumWidth(160)
        self.find_edit.setPlaceholderText("Find")
        search_row.addWidget(self.find_edit)
        self.replace_edit = QComboBox()
        self.replace_edit.setEditable(True)
        self.replace_edit.setMinimumWidth(160)
        self.replace_edit.setPlaceholderText("Replace with")
        search_row.addWidget(self.replace_edit)
        self.find_btn = QPushButton("Find next")
        self.find_btn.clicked.connect(self._find_next)
        search_row.addWidget(self.find_btn)
        self.replace_btn = QPushButton("Replace all")
        self.replace_btn.clicked.connect(self._replace_all)
        search_row.addWidget(self.replace_btn)
        search_row.addStretch(1)
        outer.addLayout(search_row)

        # Phase 7: dictionary correction check. Suggestions only —
        # nothing is changed until the user accepts one, and the
        # pre-correction text is kept in the project record so it
        # can be restored.
        dict_label = QLabel(
            "Dictionary check — scan the transcript for words matching "
            "your own correction rules (suggestions only, never automatic):")
        outer.addWidget(dict_label)
        dict_row = QHBoxLayout()
        self.dict_check_btn = QPushButton("Check against dictionary")
        self.dict_check_btn.clicked.connect(self.check_against_dictionary)
        dict_row.addWidget(self.dict_check_btn)
        self.dict_accept_btn = QPushButton("Accept selected")
        self.dict_accept_btn.clicked.connect(self._accept_selected_suggestion)
        dict_row.addWidget(self.dict_accept_btn)
        self.dict_reject_btn = QPushButton("Reject selected")
        self.dict_reject_btn.clicked.connect(self._reject_selected_suggestion)
        dict_row.addWidget(self.dict_reject_btn)
        self.dict_accept_all_btn = QPushButton("Accept all")
        self.dict_accept_all_btn.clicked.connect(self._accept_all_suggestions)
        dict_row.addWidget(self.dict_accept_all_btn)
        self.dict_reject_all_btn = QPushButton("Reject all")
        self.dict_reject_all_btn.clicked.connect(self._reject_all_suggestions)
        dict_row.addWidget(self.dict_reject_all_btn)
        self.dict_restore_btn = QPushButton("Restore original ASR text")
        self.dict_restore_btn.clicked.connect(self.restore_original_transcript)
        dict_row.addWidget(self.dict_restore_btn)
        dict_row.addStretch(1)
        outer.addLayout(dict_row)
        self.dict_list = QListWidget()
        self.dict_list.setMaximumHeight(110)
        outer.addWidget(self.dict_list)
        self.dict_status_label = QLabel()
        self.dict_status_label.setObjectName("muted")
        self.dict_status_label.setWordWrap(True)
        outer.addWidget(self.dict_status_label)

        # Export row
        export_row = QHBoxLayout()
        self.export_combo = QComboBox()
        for fmt in EXPORT_FORMATS:
            self.export_combo.addItem(fmt.upper(), fmt)
        self.export_combo.setCurrentText("SRT")
        export_row.addWidget(self.export_combo)
        self.export_btn = QPushButton("Export…")
        self.export_btn.clicked.connect(self._export_dialog)
        export_row.addWidget(self.export_btn)
        self.copy_btn = QPushButton("Copy transcript")
        self.copy_btn.clicked.connect(self._copy_transcript)
        export_row.addWidget(self.copy_btn)
        self.insert_btn = QPushButton("Insert into document")
        self.insert_btn.clicked.connect(self._insert_into_document)
        export_row.addWidget(self.insert_btn)
        export_row.addStretch(1)
        outer.addLayout(export_row)

    # -- state ------------------------------------------------------------
    def refresh(self) -> None:
        # Phase 8: turning Low-memory mode on evicts any engine kept
        # from an earlier run immediately — it must not stay resident.
        if is_low_memory(self.db):
            self._evict_cached_engine()
        self._refresh_models()
        self._refresh_projects()
        self._update_buttons()

    def _evict_cached_engine(self) -> None:
        """Unload and drop the cached ASR engine, if any."""
        engine, self._cached_engine = self._cached_engine, None
        if engine is not None:
            try:
                engine.unload()
            except Exception:
                pass

    def _engine_factory(self):
        """Engine factory for transcription runs (Phase 8): reuse
        the cached engine from the previous run when one is kept
        (normal mode); Low-memory mode never keeps one, so this
        always builds a fresh engine there."""
        if (self._cached_engine is not None
                and getattr(self._cached_engine, "is_loaded", False)):
            return self._cached_engine
        return self.engine_factory()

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
                "download a free model first — transcription cannot run "
                "without one.")
            self.model_error_label.setVisible(True)
        else:
            self.model_error_label.setVisible(False)

    def _refresh_projects(self) -> None:
        self.projects_list.clear()
        for row in self.db.list_transcriptions(limit=20):
            item = QListWidgetItem(
                f"{row['title']}  [{row['status']}]  ({row['updated_at'][:10]})")
            item.setData(Qt.UserRole, row["id"])
            self.projects_list.addItem(item)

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
        running = self._worker is not None and self._worker.isRunning()
        has_project = self.project is not None
        has_model = bool(getattr(self, "_installed_models", []))
        has_segments = bool(self._segments)
        self.start_btn.setEnabled(
            has_project and has_model and not running
            and (self.project is None
                 or self.project.status != "done"
                 or self.project.can_resume))
        self.start_btn.setText(
            "Resume transcription"
            if has_project and self.project.status in (
                "cancelled", "failed", "paused", "transcribing")
            and self.project.done_chunks > 0 else "Start transcription")
        self.pause_btn.setEnabled(running)
        self.cancel_btn.setEnabled(running)
        self.import_btn.setEnabled(not running)
        self.play_btn.setEnabled(has_project and not running)
        self.export_btn.setEnabled(has_segments)
        self.copy_btn.setEnabled(has_segments)
        self.insert_btn.setEnabled(has_segments)
        self.apply_btn.setEnabled(has_segments)
        self.find_btn.setEnabled(has_segments)
        self.replace_btn.setEnabled(has_segments)
        self.delete_btn.setEnabled(
            self.projects_list.currentItem() is not None and not running)

    # -- drag & drop --------------------------------------------------------
    def dragEnterEvent(self, event):  # noqa: N802 - Qt naming
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if Path(url.toLocalFile()).suffix.lower() in SUPPORTED_SUFFIXES:
                    event.acceptProposedAction()
                    return
        event.ignore()

    def dropEvent(self, event):  # noqa: N802 - Qt naming
        for url in event.mimeData().urls():
            path = Path(url.toLocalFile())
            if path.suffix.lower() in SUPPORTED_SUFFIXES and path.exists():
                self.import_file(path)
                return

    # -- import -------------------------------------------------------------
    def _import_dialog(self) -> None:
        filters = ("Audio files (*.wav *.mp3 *.m4a *.aac *.flac *.ogg "
                   "*.opus *.oga *.wma *.aiff *.aif *.webm);;All files (*)")
        path, _ = QFileDialog.getOpenFileName(self, "Import audio", "", filters)
        if path:
            self.import_file(Path(path))

    def import_file(self, path: str | Path) -> bool:
        """Import an audio file as a new project. Returns False on error
        (the error is shown in the status label, never swallowed)."""
        path = Path(path)
        try:
            info = probe_audio(path)
        except AudioImportError as exc:
            self._set_status(f"Could not import {path.name}: {exc}")
            return False
        if info.duration <= 0:
            self._set_status(
                f"Could not import {path.name}: the file reports no "
                "duration (it may be empty or corrupt).")
            return False
        project = TranscriptionProject.create_from_file(
            title=path.stem, source_path=path, duration=info.duration,
            audio_format=info.format_name,
            language=self.lang_combo.currentData() or "am")
        project.save_new(self.db)
        self.project = project
        self._cache_wav = None
        self._segments = []
        self._segment_owner = []
        self._show_project()
        self._set_status(
            f"Imported {path.name} — {format_duration(info.duration)}, "
            f"{info.format_name}, {project.total_chunks} chunk(s) of "
            f"{int(project.chunk_seconds)} s. Press Start to transcribe.")
        self.db.log_activity("Transcription imported",
                             f"{path.name} ({format_duration(info.duration)})")
        self.refresh()
        return True

    def _show_project(self) -> None:
        """Render the current project into every widget."""
        project = self.project
        if project is None:
            return
        self.file_label.setText(
            f"{Path(project.source_path).name} — "
            f"{format_duration(project.duration)}, {project.audio_format}, "
            f"status: {project.status}, "
            f"{project.done_chunks}/{project.total_chunks} chunks done")
        self.seek_slider.setRange(0, max(0, int(project.duration * 10)))
        self.time_label.setText(
            f"00:00 / {format_duration(project.duration)}")
        self.progress_bar.setValue(
            int(project.progress * 100) if project.total_chunks else 0)
        self._rebuild_segments_view()
        self._update_buttons()

    # -- projects -------------------------------------------------------------
    def _open_project_item(self, item: QListWidgetItem) -> None:
        project_id = item.data(Qt.UserRole)
        if project_id is None:
            return
        self.open_project(project_id)

    def open_project(self, project_id: int) -> bool:
        """Reopen a saved project (resume, edit, export)."""
        project = TranscriptionProject.load(self.db, project_id)
        if project is None:
            self._set_status(f"Project {project_id} no longer exists.")
            return False
        if self._worker is not None and self._worker.isRunning():
            self._set_status("A transcription is running — wait for it "
                             "to finish before opening another project.")
            return False
        self.player.stop()
        self._cache_wav = None
        self.project = project
        self._show_project()
        if project.can_resume:
            self._set_status(
                f"Opened {project.title} — {project.done_chunks}/"
                f"{project.total_chunks} chunks done. Press Resume to "
                "continue from the first unfinished chunk.")
        else:
            self._set_status(f"Opened {project.title} — transcription "
                             f"complete ({len(self._segments)} segments).")
        self._update_buttons()
        return True

    def _delete_project(self) -> None:
        item = self.projects_list.currentItem()
        if item is None:
            return
        project_id = item.data(Qt.UserRole)
        if project_id is None:
            return
        if self.project is not None and self.project.id == project_id:
            self.player.stop()
            self.project = None
            self._segments = []
            self._segment_owner = []
            self._rebuild_segments_view()
            self.file_label.setText("No audio file imported yet.")
        self.db.delete_transcription(project_id)
        self._set_status(f"Deleted project {project_id}.")
        self.refresh()

    # -- transcription run ----------------------------------------------------
    def _start_transcription(self) -> None:
        if self.project is None:
            self._set_status("Import an audio file first.")
            return
        model_id = self.active_model_id()
        model_path = self.store.installed_model_path(model_id)
        if model_path is None:
            self._set_status(
                f"Model '{model_id}' is not installed. Open the model "
                "manager and install it first.")
            return
        if not Path(self.project.source_path).exists():
            self._set_status(
                f"The audio file is gone: {self.project.source_path} — "
                "re-import it to transcribe again.")
            return
        self.project.status = "transcribing"
        self.project.model = model_id
        self.project.save_transcript(self.db)
        self.pause_btn.setChecked(False)
        low_memory = is_low_memory(self.db)
        self._set_status(
            f"Transcribing {Path(self.project.source_path).name} — "
            f"{self.project.total_chunks} chunk(s), "
            f"{self.project.done_chunks} already done. "
            + ("The model loads only now and unloads when done "
               "(Low-memory mode)."
               if low_memory else
               "The model loads only now and stays loaded for the "
               "next run; turn on Low-memory mode in Settings to "
               "unload it after every run."))
        worker = _TranscribeWorker(
            self.project, self._engine_factory, model_path, model_id,
            language=self.lang_combo.currentData() or "am", parent=self,
            keep_loaded=not low_memory)
        worker.progress.connect(self._on_progress)
        worker.chunk_done.connect(self._on_chunk_done)
        worker.finished.connect(self._on_run_finished)
        self._worker = worker
        self._update_buttons()
        worker.start()

    def _on_progress(self, done: int, total: int) -> None:
        self.progress_bar.setValue(int(done / total * 100) if total else 0)
        self._set_status(f"Transcribing… chunk {done}/{total} done.")
        if self.project is not None:
            self.file_label.setText(
                f"{Path(self.project.source_path).name} — "
                f"{format_duration(self.project.duration)}, "
                f"{self.project.audio_format}, status: transcribing, "
                f"{done}/{total} chunks done")

    def _on_chunk_done(self, data: dict) -> None:
        """A chunk finished (or failed): persist it immediately, then
        refresh the transcript view. Runs on the UI thread, so the
        database stays on one thread."""
        if self.project is None:
            return
        state = _chunk_state_from_dict(data)
        if 0 <= state.index < len(self.project.chunks):
            self.project.chunks[state.index] = state
            self.project.save_chunk(self.db, state)
        self.project.save_transcript(self.db)
        if state.status == "failed":
            self._set_status(
                f"Chunk {state.index} failed and was kept on record: "
                f"{state.error} The run continues with the next chunk.")
        self._rebuild_segments_view()
        self._update_buttons()

    def _on_run_finished(self, summary: dict) -> None:
        worker, self._worker = self._worker, None
        # Phase 8: in normal mode keep the loaded engine for the
        # next run (Resume / re-run skips the model load); in
        # Low-memory mode the pipeline already unloaded it — evict
        # any cached reference too, so nothing stays resident.
        transcriber = getattr(worker, "transcriber", None) \
            if worker is not None else None
        engine = getattr(transcriber, "engine", None) \
            if transcriber is not None else None
        if is_low_memory(self.db):
            self._evict_cached_engine()
        elif engine is not None and getattr(engine, "is_loaded", False):
            self._cached_engine = engine
        self.pause_btn.setChecked(False)
        if self.project is None:
            self._update_buttons()
            return
        status = summary["status"]
        failed = summary.get("failed", [])
        if status == "cancelled":
            self.project.status = "cancelled"
            self._set_status(
                f"Cancelled — {self.project.done_chunks}/"
                f"{self.project.total_chunks} chunks are done and saved. "
                "Press Resume to continue from the first unfinished chunk.")
        elif status == "failed":
            self.project.status = "failed"
            self._set_status(f"Transcription could not run: "
                             f"{summary.get('error', '')}")
        else:  # done
            if failed:
                self.project.status = "failed"
                names = ", ".join(
                    f"chunk {f['index']} "
                    f"({f['start']:.0f}s–{f['end']:.0f}s)"
                    for f in failed)
                self._set_status(
                    f"Finished with {len(failed)} failed chunk(s): {names}. "
                    "Those time ranges have no transcript yet — press "
                    "Resume to retry them. Nothing was invented for them.")
            else:
                self.project.status = "done"
                self._set_status(
                    f"Done — {len(self._segments)} segments, "
                    f"{len(self.transcript_text().split())} words. "
                    "Saved to History.")
        self.project.save_transcript(self.db)
        self.db.log_activity(
            "Transcription " + self.project.status,
            f"{self.project.title}: {self.project.done_chunks}/"
            f"{self.project.total_chunks} chunks")
        self._show_project()
        self.refresh()
        self._update_buttons()

    def _pause_toggled(self, checked: bool) -> None:
        if self._worker is not None:
            self._worker.set_paused(checked)
            self._set_status(
                "Paused — the current chunk finishes, then the run waits "
                "before the next chunk." if checked
                else "Resumed.")
            if self.project is not None:
                self.project.status = "paused" if checked else "transcribing"
        self._update_buttons()

    def _cancel_transcription(self) -> None:
        if self._worker is not None:
            self._worker.cancel()
            self._set_status("Cancelling… finished chunks are kept.")

    # -- segments view / editing ----------------------------------------------
    def transcript_text(self) -> str:
        from engine.transcription.exports import segments_to_text
        return segments_to_text(self._segments)

    def _rebuild_segments_view(self) -> None:
        """Rebuild the segments table + transcript editor from the
        project's merged segments. Preserves the (chunk, segment)
        owner of every row so edits write back to the right chunk."""
        if self.project is None:
            self._segments = []
            self._segment_owner = []
        else:
            self._segments = self.project.merged_segments()
            self._segment_owner = []
            merged = self._segments
            # Map each merged segment back to its owning chunk by
            # identity: the merge keeps the segment objects themselves.
            for seg in merged:
                owner = (-1, -1)
                for chunk in self.project.chunks:
                    if chunk.status != "done":
                        continue
                    for j, cseg in enumerate(chunk.segments):
                        if cseg is seg:
                            owner = (chunk.index, j)
                            break
                    if owner[0] >= 0:
                        break
                self._segment_owner.append(owner)
        table = self.segments_table
        table.blockSignals(True)
        table.setRowCount(len(self._segments))
        for row, seg in enumerate(self._segments):
            start_item = QTableWidgetItem(format_duration(seg.start))
            start_item.setFlags(start_item.flags() & ~Qt.ItemIsEditable)
            table.setItem(row, 0, start_item)
            end_item = QTableWidgetItem(format_duration(seg.end))
            end_item.setFlags(end_item.flags() & ~Qt.ItemIsEditable)
            table.setItem(row, 1, end_item)
            table.setItem(row, 2, QTableWidgetItem(seg.text))
        table.blockSignals(False)
        self.transcript_edit.setPlainText(
            "\n".join(seg.text for seg in self._segments))
        self._render_dict_suggestions()
        self._update_buttons()

    def _segment_clicked(self, row: int, _column: int) -> None:
        """Click a segment to jump playback to its start time."""
        if 0 <= row < len(self._segments):
            self._seek_and_play(self._segments[row].start)

    def _segment_text_edited(self, row: int, column: int) -> None:
        """A segment's text was edited in place: write it back to the
        owning chunk (persisted), then refresh the transcript view."""
        if column != 2 or self.project is None:
            return
        if not (0 <= row < len(self._segments)):
            return
        chunk_index, seg_index = self._segment_owner[row]
        if chunk_index < 0:
            return
        item = self.segments_table.item(row, 2)
        new_text = item.text() if item is not None else ""
        chunk = self.project.chunks[chunk_index]
        if 0 <= seg_index < len(chunk.segments):
            chunk.segments[seg_index].text = new_text
            self._segments[row].text = new_text
            self.project.save_chunk(self.db, chunk)
            self.project.save_transcript(self.db)
            # Refresh the plain-text editor without rebuilding the table
            # (rebuilding would move the user's cursor).
            self.transcript_edit.blockSignals(True)
            self.transcript_edit.setPlainText(
                "\n".join(seg.text for seg in self._segments))
            self.transcript_edit.blockSignals(False)

    def _apply_text_edits(self) -> None:
        """Apply the plain-text editor back to the segments, one line
        per segment. The line count must match the segment count —
        otherwise nothing changes and the user is told why (deleting
        or adding a line would silently reassign text to the wrong
        timestamps)."""
        if self.project is None:
            return
        lines = self.transcript_edit.toPlainText().split("\n")
        while lines and lines[-1] == "":
            lines.pop()
        if len(lines) != len(self._segments):
            self._set_status(
                f"Could not apply edits: the transcript has {len(lines)} "
                f"line(s) but there are {len(self._segments)} segment(s) — "
                "one line per segment. Nothing was changed; add or remove "
                "lines so the counts match, or edit a segment's text "
                "directly in the table above.")
            return
        changed_chunks: set[int] = set()
        for row, line in enumerate(lines):
            chunk_index, seg_index = self._segment_owner[row]
            if chunk_index < 0:
                continue
            chunk = self.project.chunks[chunk_index]
            if 0 <= seg_index < len(chunk.segments):
                if chunk.segments[seg_index].text != line:
                    chunk.segments[seg_index].text = line
                    self._segments[row].text = line
                    changed_chunks.add(chunk_index)
        for chunk_index in changed_chunks:
            self.project.save_chunk(self.db, self.project.chunks[chunk_index])
        self.project.save_transcript(self.db)
        self._rebuild_segments_view()
        self._set_status("Edits applied to the segments.")

    # -- search & replace -------------------------------------------------------
    def _find_next(self) -> None:
        query = self.find_edit.currentText().strip()
        if not query or not self._segments:
            return
        current = self.segments_table.currentRow()
        start = current + 1 if current >= 0 else 0
        for offset in range(len(self._segments)):
            row = (start + offset) % len(self._segments)
            if query.lower() in self._segments[row].text.lower():
                self.segments_table.selectRow(row)
                self.segments_table.scrollToItem(
                    self.segments_table.item(row, 0))
                self._set_status(f"Found at {format_duration(self._segments[row].start)}.")
                return
        self._set_status(f"'{query}' not found in the transcript.")

    def _replace_all(self) -> None:
        query = self.find_edit.currentText()
        replacement = self.replace_edit.currentText()
        if not query or not self._segments or self.project is None:
            return
        count = 0
        changed_chunks: set[int] = set()
        for row, seg in enumerate(self._segments):
            if query in seg.text:
                new_text = seg.text.replace(query, replacement)
                count += seg.text.count(query)
                seg.text = new_text
                chunk_index, seg_index = self._segment_owner[row]
                if chunk_index >= 0:
                    chunk = self.project.chunks[chunk_index]
                    if 0 <= seg_index < len(chunk.segments):
                        chunk.segments[seg_index].text = new_text
                        changed_chunks.add(chunk_index)
        for chunk_index in changed_chunks:
            self.project.save_chunk(self.db, self.project.chunks[chunk_index])
        self.project.save_transcript(self.db)
        self._rebuild_segments_view()
        self._set_status(f"Replaced {count} occurrence(s) of '{query}'.")

    # -- Phase 7: dictionary correction suggestions -----------------------
    def check_against_dictionary(self) -> list[dict]:
        """Scan the finished transcript for words matching the user's
        correction rules and list each match as a suggestion.

        Returns the suggestion list (each: row, start, end, wrong,
        correct, context, chunk_index, seg_index). Nothing in the
        transcript is changed by this call. The first time it runs
        for a project, the current (pre-correction) segment texts are
        stored in the project record as a JSON list, so they can be
        restored later with :meth:`restore_original_transcript`.
        """
        if self.project is None or not self._segments:
            self.dict_status_label.setText(
                "Nothing to check — transcribe something first.")
            self._dict_suggestions = []
            self._render_dict_suggestions()
            return []
        if not self.dictionary.corrections():
            self.dict_status_label.setText(
                "No correction rules in your dictionary yet — add one "
                "(wrong form → correct form) on the Dictionary page.")
            self._dict_suggestions = []
            self._render_dict_suggestions()
            return []
        # Preserve the pre-correction text (once per project).
        row = self.db.get_transcription_project(self.project.id)
        if row is not None and not (row.get("pre_correction_transcript") or ""):
            original = [seg.text for seg in self._segments]
            self.db.set_pre_correction_transcript(
                self.project.id, json.dumps(original, ensure_ascii=False))
        self._dict_rejected = set()
        self._dict_suggestions = self._scan_dict_suggestions()
        if not self._dict_suggestions:
            self.dict_status_label.setText(
                "No matches — none of your correction rules appear in "
                "this transcript.")
        else:
            self.dict_status_label.setText(
                f"{len(self._dict_suggestions)} suggestion(s). Accept or "
                "reject each one — nothing changes until you accept it.")
        self._render_dict_suggestions()
        return list(self._dict_suggestions)

    def _scan_dict_suggestions(self) -> list[dict]:
        """Re-scan the current segments for correction matches,
        honouring the rejected set. Pure read — changes nothing."""
        out = []
        for row_idx, seg in enumerate(self._segments):
            chunk_index, seg_index = self._segment_owner[row_idx] \
                if row_idx < len(self._segment_owner) else (-1, -1)
            for sugg in find_correction_suggestions(seg.text, self.dictionary):
                if (row_idx, sugg.wrong, sugg.correct) in self._dict_rejected:
                    continue
                out.append({
                    "row": row_idx,
                    "start": sugg.start,
                    "end": sugg.end,
                    "wrong": sugg.wrong,
                    "correct": sugg.correct,
                    "context": sugg.context,
                    "chunk_index": chunk_index,
                    "seg_index": seg_index,
                })
        return out

    def _render_dict_suggestions(self) -> None:
        self.dict_list.clear()
        for sugg in self._dict_suggestions:
            seg = self._segments[sugg["row"]]
            item = QListWidgetItem(
                f"“{sugg['wrong']}” → “{sugg['correct']}”  "
                f"[{format_duration(seg.start)}]  {sugg['context']}")
            self.dict_list.addItem(item)
        has = bool(self._dict_suggestions)
        self.dict_accept_btn.setEnabled(has)
        self.dict_reject_btn.setEnabled(has)
        self.dict_accept_all_btn.setEnabled(has)
        self.dict_reject_all_btn.setEnabled(has)
        row = self.db.get_transcription_project(self.project.id) \
            if self.project is not None else None
        self.dict_restore_btn.setEnabled(
            bool(row and (row.get("pre_correction_transcript") or "")))

    def _apply_dict_suggestion(self, sugg: dict) -> bool:
        """Apply one accepted suggestion to its segment (in place,
        persisted to the owning chunk + transcript). Returns False
        when the segment/word no longer matches."""
        row_idx = sugg["row"]
        if not (0 <= row_idx < len(self._segments)):
            return False
        seg = self._segments[row_idx]
        text = seg.text
        if text[sugg["start"]:sugg["end"]] != sugg["wrong"]:
            return False
        new_text = (text[:sugg["start"]] + sugg["correct"]
                    + text[sugg["end"]:])
        chunk_index, seg_index = sugg["chunk_index"], sugg["seg_index"]
        if self.project is not None and chunk_index >= 0:
            chunk = self.project.chunks[chunk_index]
            if 0 <= seg_index < len(chunk.segments):
                chunk.segments[seg_index].text = new_text
                self.project.save_chunk(self.db, chunk)
        seg.text = new_text
        if self.project is not None:
            self.project.save_transcript(self.db)
        return True

    def _accept_selected_suggestion(self) -> None:
        item = self.dict_list.currentItem()
        if item is None:
            return
        idx = self.dict_list.row(item)
        if not (0 <= idx < len(self._dict_suggestions)):
            return
        sugg = self._dict_suggestions[idx]
        if self._apply_dict_suggestion(sugg):
            self._rebuild_segments_view()
        self._dict_suggestions = self._scan_dict_suggestions()
        self._render_dict_suggestions()
        self.dict_status_label.setText(
            f"Accepted “{sugg['wrong']}” → “{sugg['correct']}”. "
            f"{len(self._dict_suggestions)} suggestion(s) left.")

    def _reject_selected_suggestion(self) -> None:
        item = self.dict_list.currentItem()
        if item is None:
            return
        idx = self.dict_list.row(item)
        if not (0 <= idx < len(self._dict_suggestions)):
            return
        sugg = self._dict_suggestions.pop(idx)
        self._dict_rejected.add(
            (sugg["row"], sugg["wrong"], sugg["correct"]))
        self._render_dict_suggestions()
        self.dict_status_label.setText(
            f"Rejected “{sugg['wrong']}” → “{sugg['correct']}” — "
            "the transcript is unchanged.")

    def _accept_all_suggestions(self) -> None:
        """Accept every listed suggestion. Applied latest-first per
        segment so earlier word offsets stay valid."""
        if not self._dict_suggestions:
            return
        applied = 0
        for sugg in sorted(self._dict_suggestions,
                           key=lambda s: (s["row"], s["start"]),
                           reverse=True):
            if self._apply_dict_suggestion(sugg):
                applied += 1
        self._rebuild_segments_view()
        self._dict_suggestions = self._scan_dict_suggestions()
        self._render_dict_suggestions()
        self.dict_status_label.setText(
            f"Accepted {applied} correction(s).")

    def _reject_all_suggestions(self) -> None:
        count = len(self._dict_suggestions)
        for sugg in self._dict_suggestions:
            self._dict_rejected.add(
                (sugg["row"], sugg["wrong"], sugg["correct"]))
        self._dict_suggestions = []
        self._render_dict_suggestions()
        self.dict_status_label.setText(
            f"Rejected all {count} suggestion(s) — the transcript is "
            "unchanged.")

    def restore_original_transcript(self) -> bool:
        """Restore the pre-correction ASR text stored in the project
        record (captured on the first dictionary check). Returns False
        when nothing was stored or the segment counts no longer match."""
        if self.project is None:
            return False
        row = self.db.get_transcription_project(self.project.id)
        stored = (row or {}).get("pre_correction_transcript") or ""
        if not stored:
            self.dict_status_label.setText(
                "No original text was stored for this project — run "
                "“Check against dictionary” first, then accept a "
                "correction.")
            return False
        try:
            original = json.loads(stored)
        except ValueError:
            # Plain-text fallback: one segment per line.
            original = [line for line in stored.split("\n")]
        if not isinstance(original, list) or len(original) != len(self._segments):
            self.dict_status_label.setText(
                "Could not restore: the stored original text no longer "
                f"matches the transcript ({len(original) if isinstance(original, list) else '?'} "
                f"vs {len(self._segments)} segments). Nothing was changed.")
            return False
        changed_chunks: set[int] = set()
        for row_idx, text in enumerate(original):
            chunk_index, seg_index = self._segment_owner[row_idx]
            if chunk_index < 0:
                continue
            chunk = self.project.chunks[chunk_index]
            if 0 <= seg_index < len(chunk.segments):
                chunk.segments[seg_index].text = str(text)
                self._segments[row_idx].text = str(text)
                changed_chunks.add(chunk_index)
        for chunk_index in changed_chunks:
            self.project.save_chunk(self.db, self.project.chunks[chunk_index])
        self.project.save_transcript(self.db)
        self._dict_suggestions = []
        self._rebuild_segments_view()
        self._render_dict_suggestions()
        self.dict_status_label.setText(
            "Original ASR text restored — all dictionary corrections "
            "on this transcript were undone.")
        return True

    # -- playback ---------------------------------------------------------------
    def _playback_duration(self) -> float:
        """Duration the player should report: the project length,
        capped at the Low-memory playback-cache cap (the cache WAV
        itself is only that long in Low-memory mode)."""
        cap = playback_cache_max_seconds(self.db)
        duration = self.project.duration if self.project else 0.0
        return min(duration, cap) if cap is not None else duration

    def _ensure_playback_cache(self) -> bool:
        """Decode the source file once to a temp WAV for playback.
        Returns False (with a status message) when decoding fails.

        Phase 8: in Low-memory mode the cache is capped at the first
        10 minutes of audio (see playback_cache_max_seconds) — the
        temp file stays bounded instead of growing with the source
        file, and seeking past the cap stops at the cache end.
        """
        if self.project is None:
            return False
        if self._cache_wav is not None and self._cache_wav.exists():
            return True
        try:
            dest = Path(self._cache_tmp.name) / "playback.wav"
            decode_to_wav(self.project.source_path, dest,
                          max_seconds=playback_cache_max_seconds(self.db))
            self._cache_wav = dest
            return True
        except AudioImportError as exc:
            self._set_status(f"Could not prepare playback: {exc}")
            return False

    def _play_pause(self) -> None:
        if self.project is None:
            return
        if self.player.is_playing:
            self.player.pause()
            self.play_btn.setText("▶  Play")
            self._play_timer.stop()
            return
        if not self._ensure_playback_cache():
            return
        try:
            if self.player.state in ("idle", "ended"):
                self.player.load(self._cache_wav,
                                 duration=self._playback_duration())
            self.player.play()
        except PlaybackError as exc:
            self._set_status(f"Playback failed: {exc}")
            return
        self.play_btn.setText("⏸  Pause")
        self._play_timer.start()

    def _seek_and_play(self, seconds: float) -> None:
        """Jump playback to ``seconds`` and start playing there."""
        if self.project is None:
            return
        if not self._ensure_playback_cache():
            return
        try:
            if self.player.state in ("idle", "ended"):
                self.player.load(self._cache_wav,
                                 duration=self._playback_duration())
            self.player.seek(seconds)
            if not self.player.is_playing:
                self.player.play()
        except PlaybackError as exc:
            self._set_status(f"Playback failed: {exc}")
            return
        self.play_btn.setText("⏸  Pause")
        self._play_timer.start()

    def _poll_playback(self) -> None:
        if self.project is None:
            return
        pos = self.player.position
        self.seek_slider.blockSignals(True)
        self.seek_slider.setValue(int(pos * 10))
        self.seek_slider.blockSignals(False)
        self.time_label.setText(
            f"{format_duration(pos)} / {format_duration(self.project.duration)}")
        if self.player.state == "ended":
            self.player.stop_output()
            self.play_btn.setText("▶  Play")
            self._play_timer.stop()

    def _seek_slider_moved(self, value: int) -> None:
        if self.project is None:
            return
        seconds = value / 10.0
        try:
            if self.player.state == "idle":
                if not self._ensure_playback_cache():
                    return
                self.player.load(self._cache_wav,
                                 duration=self._playback_duration())
            self.player.seek(seconds)
        except PlaybackError as exc:
            self._set_status(f"Playback failed: {exc}")

    # -- output -------------------------------------------------------------------
    def export_to(self, fmt: str, path: str | Path) -> Path | None:
        """Export the current transcript to ``path`` in format ``fmt``.
        Returns the path, or None (with a status message) when there
        is nothing to export."""
        if not self._segments or self.project is None:
            self._set_status("Nothing to export — transcribe something first.")
            return None
        try:
            return export_transcript(
                self._segments, fmt, path,
                title=self.project.title,
                source=self.project.source_path,
                language=self.project.language,
                model=self.project.model,
                duration=self.project.duration)
        except (ValueError, OSError) as exc:
            self._set_status(f"Export failed: {exc}")
            return None

    def _export_dialog(self) -> None:
        if not self._segments or self.project is None:
            self._set_status("Nothing to export — transcribe something first.")
            return
        fmt = self.export_combo.currentData()
        filters = {
            "txt": "Text (*.txt)",
            "docx": "Word document (*.docx)",
            "srt": "SubRip subtitles (*.srt)",
            "vtt": "WebVTT subtitles (*.vtt)",
            "json": "JSON (*.json)",
        }
        default_name = f"{self.project.title}.{fmt}"
        path, _ = QFileDialog.getSaveFileName(
            self, "Export transcript", default_name, filters.get(fmt, "All files (*)"))
        if not path:
            return
        out = self.export_to(fmt, path)
        if out is not None:
            self._set_status(f"Exported {fmt.upper()} to {out}.")

    def _copy_transcript(self) -> None:
        text = self.transcript_text()
        if text:
            QApplication.clipboard().setText(text)
            self._set_status("Copied to the clipboard.")

    def _insert_into_document(self) -> None:
        text = self.transcript_text()
        if not text.strip():
            return
        if self.on_insert_text:
            self.on_insert_text(text)
            self._set_status("Inserted into the active document at the cursor.")

    def retranslate(self, lang: str) -> None:
        self.lang = lang
        self.title_label.setText(tr(lang, "nav_transcription"))
