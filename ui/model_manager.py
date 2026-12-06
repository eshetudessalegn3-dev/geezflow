"""AI Models page — the model manager (Phase 5).

Lists every candidate model from ``models/model_registry.json`` with
its verified license, size, RAM need and quality notes. The user
drives everything explicitly:

* Download — with the user's press only; progress bar, resumable
  (a partial file resumes), interruptible (Cancel stops it, the
  partial file is kept for the next attempt).
* Install — makes a downloaded model loadable. CTranslate2 models
  copy into place; Shook Tiny runs its one-time conversion and says
  exactly what is missing when the conversion tools are not
  installed (it never pretends to have installed it).
* Select — sets the active model (``voice_model`` setting). Only the
  active model is ever loaded, and only when transcription runs.
* Remove — deletes the model's files from the user-data folder.
* Info — the full verified record for the model.

Downloads go to the user-data models folder, never next to the
program. No model is bundled with the installer. Models marked
``offered: false`` in the registry (unverified license or no
backend) are shown greyed out with the reason — they cannot be
downloaded from here.
"""

import threading

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.configuration import models_dir
from database.database import Database
from engine.voice.model_store import ModelStore, ModelStoreError, list_models
from ui.i18n import tr


def _fmt_status(status: str, active: bool) -> str:
    if active:
        return "Active"
    return {
        "not-downloaded": "Not downloaded",
        "downloaded": "Downloaded — needs install",
        "installed": "Installed",
    }.get(status, status)


class _DownloadWorker(QThread):
    progress = Signal(int, int)  # done bytes, total bytes (0 = unknown)
    finished_ok = Signal(str)    # model id
    failed = Signal(str)         # error message

    def __init__(self, store: ModelStore, model_id: str, parent=None):
        super().__init__(parent)
        self.store = store
        self.model_id = model_id
        self.stop_event = threading.Event()

    def run(self):  # noqa: N802 - Qt naming
        try:
            self.store.download(
                self.model_id,
                progress_cb=lambda d, t: self.progress.emit(d, t or 0),
                stop_event=self.stop_event)
            self.finished_ok.emit(self.model_id)
        except Exception as exc:
            self.failed.emit(str(exc))


class _InstallWorker(QThread):
    finished_ok = Signal(str)
    failed = Signal(str)

    def __init__(self, store: ModelStore, model_id: str, parent=None):
        super().__init__(parent)
        self.store = store
        self.model_id = model_id

    def run(self):  # noqa: N802 - Qt naming
        try:
            self.store.install(self.model_id)
            self.finished_ok.emit(self.model_id)
        except Exception as exc:
            self.failed.emit(str(exc))


class ModelManagerPage(QWidget):
    """Model manager workspace (replaces the Phase 5 placeholder)."""

    def __init__(self, db: Database, lang: str = "en",
                 on_setting_change=None, parent=None, store=None):
        super().__init__(parent)
        self.db = db
        self.lang = lang
        self.on_setting_change = on_setting_change
        self.store = store or ModelStore(models_dir())
        # Test seam: replace with a callable(title, text) -> bool.
        self.confirm_handler = self._ask_confirm
        self._worker: QThread | None = None
        self._build_ui()
        self.refresh()
        self.retranslate(lang)

    # -- construction ---------------------------------------------------
    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 24, 28, 28)
        outer.setSpacing(12)

        self.title_label = QLabel()
        self.title_label.setObjectName("heading")
        outer.addWidget(self.title_label)

        self.intro_label = QLabel(
            "Free local speech models. Nothing is downloaded without you "
            "pressing Download, and nothing is bundled with the installer. "
            "Models live in your user-data folder, not next to the program.")
        self.intro_label.setWordWrap(True)
        self.intro_label.setObjectName("muted")
        outer.addWidget(self.intro_label)

        self.list_widget = QListWidget()
        self.list_widget.currentRowChanged.connect(self._selection_changed)
        outer.addWidget(self.list_widget, 1)

        self.detail = QTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setMaximumHeight(150)
        outer.addWidget(self.detail)

        btns = QHBoxLayout()
        self.download_btn = QPushButton("Download")
        self.download_btn.clicked.connect(self._download_selected)
        btns.addWidget(self.download_btn)
        self.cancel_btn = QPushButton("Cancel download")
        self.cancel_btn.clicked.connect(self._cancel_download)
        self.cancel_btn.setEnabled(False)
        btns.addWidget(self.cancel_btn)
        self.install_btn = QPushButton("Install")
        self.install_btn.clicked.connect(self._install_selected)
        btns.addWidget(self.install_btn)
        self.select_btn = QPushButton("Select as active model")
        self.select_btn.clicked.connect(self._select_selected)
        btns.addWidget(self.select_btn)
        self.remove_btn = QPushButton("Remove")
        self.remove_btn.clicked.connect(self._remove_selected)
        btns.addWidget(self.remove_btn)
        btns.addStretch(1)
        outer.addLayout(btns)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setVisible(False)
        outer.addWidget(self.progress)
        self.status_label = QLabel()
        self.status_label.setObjectName("muted")
        self.status_label.setWordWrap(True)
        outer.addWidget(self.status_label)

    # -- state ------------------------------------------------------------
    def refresh(self) -> None:
        active = self.db.get_setting("voice_model", "") or ""
        self._models = list_models(self.store.registry_path)
        self.list_widget.clear()
        for entry in self._models:
            status = self.store.status(entry["id"])
            offered = entry.get("offered", True)
            label = (
                f"{entry['name']}  —  {entry.get('size_display', '?')}  —  "
                f"License: {entry.get('license') or 'NOT STATED'}  —  "
                f"{_fmt_status(status, active == entry['id'])}"
            )
            if not offered:
                label += f"  —  NOT OFFERED: {entry.get('not_offered_reason', '')}"
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, entry["id"])
            if not offered:
                item.setFlags(item.flags() & ~Qt.ItemIsSelectable)
            self.list_widget.addItem(item)
        if self.list_widget.count() and self.list_widget.currentRow() < 0:
            self.list_widget.setCurrentRow(0)
        self._update_buttons()
        self._show_detail()

    def _selected_id(self) -> str | None:
        item = self.list_widget.currentItem()
        return item.data(Qt.UserRole) if item else None

    def _selected_entry(self) -> dict | None:
        model_id = self._selected_id()
        if model_id is None:
            return None
        for entry in self._models:
            if entry["id"] == model_id:
                return entry
        return None

    def _selection_changed(self, _row: int) -> None:
        self._show_detail()
        self._update_buttons()

    def _show_detail(self) -> None:
        entry = self._selected_entry()
        if entry is None:
            self.detail.setPlainText("")
            return
        lines = [
            f"Name: {entry['name']}",
            f"Source: {entry.get('source_url', '')}",
            f"License: {entry.get('license') or 'NOT STATED'}",
            f"Size: {entry.get('size_display', '?')}",
            f"Parameters: {entry.get('params', '?')}",
            f"Languages: {', '.join(entry.get('languages', []))}",
            f"Recommended RAM: {entry.get('recommended_ram_mb', '?')} MB",
            f"CPU compatible: {'yes' if entry.get('cpu_compatible') else 'no'}",
            f"Format: {entry.get('format', '?')}  |  Runtime: {entry.get('runtime', '?')}",
            "",
            entry.get("description", ""),
            "",
            "Quality notes:",
            entry.get("quality_notes", ""),
        ]
        if entry.get("license_note"):
            lines += ["", "License note:", entry["license_note"]]
        if entry.get("conversion", {}).get("needed"):
            lines += ["", "One-time conversion needed:",
                      str(entry["conversion"].get("command", ""))]
        if not entry.get("offered", True):
            lines += ["", "NOT OFFERED: " + str(entry.get("not_offered_reason", ""))]
        self.detail.setPlainText("\n".join(lines))

    def _update_buttons(self) -> None:
        busy = self._worker is not None and self._worker.isRunning()
        entry = self._selected_entry()
        active = self.db.get_setting("voice_model", "") or ""
        if entry is None or busy:
            for b in (self.download_btn, self.install_btn,
                      self.select_btn, self.remove_btn):
                b.setEnabled(False)
            self.cancel_btn.setEnabled(busy)
            return
        offered = entry.get("offered", True)
        status = self.store.status(entry["id"])
        self.download_btn.setEnabled(offered and status == "not-downloaded")
        self.install_btn.setEnabled(offered and status == "downloaded")
        self.select_btn.setEnabled(
            offered and status == "installed" and active != entry["id"])
        self.remove_btn.setEnabled(status in ("downloaded", "installed"))
        self.cancel_btn.setEnabled(False)

    # -- actions ------------------------------------------------------------
    def _download_selected(self) -> None:
        model_id = self._selected_id()
        if model_id is None:
            return
        self.progress.setVisible(True)
        self.progress.setValue(0)
        self.status_label.setText(f"Downloading {model_id}…")
        worker = _DownloadWorker(self.store, model_id, self)
        worker.progress.connect(self._on_download_progress)
        worker.finished_ok.connect(self._on_task_done)
        worker.failed.connect(self._on_task_failed)
        worker.finished.connect(self._on_worker_finished)
        self._worker = worker
        self._update_buttons()
        worker.start()

    def _on_download_progress(self, done: int, total: int) -> None:
        if total > 0:
            self.progress.setValue(int(done * 100 / total))
            self.status_label.setText(
                f"Downloading… {done // (1024 * 1024)} / "
                f"{total // (1024 * 1024)} MB")
        else:
            self.status_label.setText(f"Downloading… {done // 1024} KB")

    def _cancel_download(self) -> None:
        if isinstance(self._worker, _DownloadWorker):
            self._worker.stop_event.set()
            self.store.cancel_download(self._worker.model_id)
            self.status_label.setText("Cancelling download…")

    def _install_selected(self) -> None:
        model_id = self._selected_id()
        if model_id is None:
            return
        self.status_label.setText(
            f"Installing {model_id}… (conversion can take a few minutes)")
        worker = _InstallWorker(self.store, model_id, self)
        worker.finished_ok.connect(self._on_task_done)
        worker.failed.connect(self._on_task_failed)
        worker.finished.connect(self._on_worker_finished)
        self._worker = worker
        self._update_buttons()
        worker.start()

    def _on_task_done(self, model_id: str) -> None:
        self.status_label.setText(f"{model_id}: done.")
        self.db.log_activity("Model installed", model_id)
        self.refresh()

    def _on_task_failed(self, message: str) -> None:
        self.status_label.setText(message)
        self.refresh()

    def _on_worker_finished(self) -> None:
        self._worker = None
        self.progress.setVisible(False)
        self._update_buttons()

    def _select_selected(self) -> None:
        model_id = self._selected_id()
        if model_id is None:
            return
        if self.on_setting_change:
            self.on_setting_change("voice_model", model_id)
        else:
            self.db.set_setting("voice_model", model_id)
        self.db.log_activity("Active voice model selected", model_id)
        self.status_label.setText(f"Active model: {model_id}")
        self.refresh()

    def _remove_selected(self) -> None:
        entry = self._selected_entry()
        if entry is None:
            return
        if not self.confirm_handler(
                "Remove model?",
                f"Delete all downloaded files for {entry['name']}?"):
            return
        self.store.remove(entry["id"])
        if (self.db.get_setting("voice_model", "") or "") == entry["id"]:
            if self.on_setting_change:
                self.on_setting_change("voice_model", "")
            else:
                self.db.set_setting("voice_model", "")
        self.db.log_activity("Model removed", entry["id"])
        self.status_label.setText(f"Removed {entry['id']}.")
        self.refresh()

    def _ask_confirm(self, title: str, text: str) -> bool:
        return QMessageBox.question(
            self, title, text,
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes

    def retranslate(self, lang: str) -> None:
        self.lang = lang
        self.title_label.setText(tr(lang, "nav_ai_models"))
