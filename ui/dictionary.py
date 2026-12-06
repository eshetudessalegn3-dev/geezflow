"""Personal Dictionary page (Phase 7).

The user's own vocabulary — custom words, personal names, technical
terms, frequently used expressions, abbreviations and
transcription-correction rules — stored in the ``dictionary`` table.

The dictionary starts EMPTY: there is no built-in Amharic wordlist,
and the empty state says so. It grows only from the user's entries.

List: searchable, filterable by type. Add / edit / delete (delete asks
for confirmation). Import / export JSON and CSV with round-trip
fidelity (see engine/dictionary/dictionary.py). The "Test" area lets
the user type a word and see matching suggestions and abbreviation
expansions; an abbreviation preview shows exactly what will be
inserted — nothing here changes any document.
"""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from database.database import Database, ENTRY_TYPES
from engine.dictionary import (
    ENTRY_TYPE_LABELS,
    PersonalDictionary,
    export_dictionary,
    import_dictionary,
)
from ui.i18n import tr


class EntryDialog(QDialog):
    """Add / edit one dictionary entry."""

    def __init__(self, parent=None, entry: dict | None = None):
        super().__init__(parent)
        self.setWindowTitle("Edit entry" if entry else "Add entry")
        self.entry = entry
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.term_edit = QLineEdit()
        form.addRow("Term (word / name / short form / wrong form):",
                    self.term_edit)
        self.type_combo = QComboBox()
        for key in ENTRY_TYPES:
            self.type_combo.addItem(ENTRY_TYPE_LABELS[key], key)
        form.addRow("Type:", self.type_combo)
        self.expansion_edit = QLineEdit()
        self.expansion_edit.setPlaceholderText(
            "For abbreviations: the full text. For corrections: the "
            "correct form. Empty for other types.")
        form.addRow("Expansion / correct form:", self.expansion_edit)
        self.note_edit = QLineEdit()
        form.addRow("Note (optional):", self.note_edit)
        layout.addLayout(form)
        self.hint_label = QLabel(
            "Abbreviations expand only when you accept the suggestion — "
            "never silently. Corrections only ever produce suggestions.")
        self.hint_label.setWordWrap(True)
        self.hint_label.setObjectName("muted")
        layout.addWidget(self.hint_label)
        if entry is not None:
            self.term_edit.setText(entry["term"])
            idx = self.type_combo.findData(entry["entry_type"])
            if idx >= 0:
                self.type_combo.setCurrentIndex(idx)
            self.expansion_edit.setText(entry.get("expansion", ""))
            self.note_edit.setText(entry.get("note", ""))
        buttons = QDialogButtonBox(
            QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def values(self) -> dict:
        return {
            "term": self.term_edit.text().strip(),
            "entry_type": self.type_combo.currentData(),
            "expansion": self.expansion_edit.text().strip(),
            "note": self.note_edit.text().strip(),
        }


class DictionaryPage(QWidget):
    """Dictionary workspace (replaces the Phase 7 placeholder)."""

    def __init__(self, db: Database, lang: str = "en", parent=None):
        super().__init__(parent)
        self.db = db
        self.lang = lang
        self.dictionary = PersonalDictionary(db)
        # Test seam: replace with a callable(title, text) -> bool.
        self.confirm_handler = self._ask_delete
        self._build_ui()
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

        self.empty_label = QLabel(
            "Your personal dictionary is empty. There is no built-in "
            "Amharic wordlist — this dictionary grows only from words, "
            "names, terms and abbreviations YOU add below. Suggestions "
            "and expansions come from your entries alone.")
        self.empty_label.setWordWrap(True)
        self.empty_label.setObjectName("muted")
        outer.addWidget(self.empty_label)

        # Search + type filter
        filter_row = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Search term, expansion or note…")
        self.search_edit.textChanged.connect(self.refresh)
        filter_row.addWidget(self.search_edit, 1)
        self.type_combo = QComboBox()
        self.type_combo.addItem("All types", "")
        for key in ENTRY_TYPES:
            self.type_combo.addItem(ENTRY_TYPE_LABELS[key], key)
        self.type_combo.currentIndexChanged.connect(self.refresh)
        filter_row.addWidget(self.type_combo)
        outer.addLayout(filter_row)

        self.list_widget = QListWidget()
        self.list_widget.itemDoubleClicked.connect(self._edit_selected)
        outer.addWidget(self.list_widget, 1)

        # CRUD + import/export
        btns = QHBoxLayout()
        self.add_btn = QPushButton("Add…")
        self.add_btn.clicked.connect(self._add_entry)
        btns.addWidget(self.add_btn)
        self.edit_btn = QPushButton("Edit…")
        self.edit_btn.clicked.connect(self._edit_selected)
        btns.addWidget(self.edit_btn)
        self.delete_btn = QPushButton("Delete")
        self.delete_btn.clicked.connect(self._delete_selected)
        btns.addWidget(self.delete_btn)
        btns.addStretch(1)
        self.import_btn = QPushButton("Import…")
        self.import_btn.clicked.connect(self._import_dialog)
        btns.addWidget(self.import_btn)
        self.export_json_btn = QPushButton("Export JSON…")
        self.export_json_btn.clicked.connect(
            lambda: self._export_dialog("json"))
        btns.addWidget(self.export_json_btn)
        self.export_csv_btn = QPushButton("Export CSV…")
        self.export_csv_btn.clicked.connect(
            lambda: self._export_dialog("csv"))
        btns.addWidget(self.export_csv_btn)
        outer.addLayout(btns)

        self.status_label = QLabel()
        self.status_label.setObjectName("muted")
        self.status_label.setWordWrap(True)
        outer.addWidget(self.status_label)

        # Test area
        self.test_label = QLabel(
            "Try it out — type a word to see matching suggestions and "
            "abbreviation expansions (nothing is inserted anywhere):")
        outer.addWidget(self.test_label)
        test_row = QHBoxLayout()
        self.test_edit = QLineEdit()
        self.test_edit.setPlaceholderText("Type a word, e.g. btw")
        self.test_edit.textChanged.connect(self._run_test)
        test_row.addWidget(self.test_edit, 1)
        outer.addLayout(test_row)
        self.test_results = QTextEdit()
        self.test_results.setReadOnly(True)
        self.test_results.setMaximumHeight(110)
        outer.addWidget(self.test_results)

    # -- state ------------------------------------------------------------
    def refresh(self) -> None:
        """Re-read the entries (called on navigate and after edits)."""
        query = self.search_edit.text() if hasattr(self, "search_edit") else ""
        entry_type = self.type_combo.currentData() or None
        entries = self.dictionary.list(entry_type=entry_type, query=query)
        self.list_widget.clear()
        for entry in entries:
            label = entry["term"]
            if entry["entry_type"] == "abbreviation":
                label += f"  →  {entry['expansion']}"
            elif entry["entry_type"] == "correction":
                label += f"  →  {entry['expansion']}  (correction)"
            label += f"  [{ENTRY_TYPE_LABELS[entry['entry_type']]}]"
            if entry.get("note"):
                label += f"  — {entry['note']}"
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, entry["id"])
            self.list_widget.addItem(item)
        total = self.dictionary.count()
        self.empty_label.setVisible(total == 0)
        self.status_label.setText(
            f"{len(entries)} shown, {total} entr{'y' if total == 1 else 'ies'}"
            " in total.")

    def selected_entry_id(self) -> int | None:
        item = self.list_widget.currentItem()
        return item.data(Qt.UserRole) if item is not None else None

    # -- CRUD ---------------------------------------------------------------
    def _add_entry(self) -> None:
        dialog = EntryDialog(self)
        if dialog.exec() != QDialog.Accepted:
            return
        values = dialog.values()
        if not values["term"]:
            self.status_label.setText("Cannot add an entry with an empty term.")
            return
        self.dictionary.add(**values)
        self.db.log_activity("Dictionary entry added", values["term"])
        self.refresh()

    def _edit_selected(self) -> None:
        entry_id = self.selected_entry_id()
        if entry_id is None:
            return
        entry = self.dictionary.get(entry_id)
        if entry is None:
            return
        dialog = EntryDialog(self, entry)
        if dialog.exec() != QDialog.Accepted:
            return
        values = dialog.values()
        if not values["term"]:
            self.status_label.setText("Cannot save an entry with an empty term.")
            return
        self.dictionary.update(entry_id, **values)
        self.refresh()

    def _delete_selected(self) -> None:
        entry_id = self.selected_entry_id()
        if entry_id is None:
            return
        entry = self.dictionary.get(entry_id)
        if entry is None:
            return
        if not self.confirm_handler(
                "Delete dictionary entry?",
                f"Delete “{entry['term']}” ({ENTRY_TYPE_LABELS[entry['entry_type']]})? "
                "This cannot be undone."):
            return
        self.dictionary.delete(entry_id)
        self.refresh()

    def _ask_delete(self, title: str, text: str) -> bool:
        answer = QMessageBox.question(
            self, title, text,
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        return answer == QMessageBox.Yes

    # -- import / export ------------------------------------------------------
    def _import_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Import dictionary",
            "", "Dictionary files (*.json *.csv);;JSON (*.json);;CSV (*.csv)")
        if path:
            self.import_file(path)

    def import_file(self, path: str | Path) -> dict:
        """Import a JSON/CSV file; returns the import report dict."""
        try:
            report = import_dictionary(self.dictionary, path)
        except Exception as exc:
            self.status_label.setText(f"Import failed: {exc}")
            return {"imported": 0, "skipped": 0, "errors": [str(exc)]}
        msg = (f"Imported {report['imported']} entr"
               f"{'y' if report['imported'] == 1 else 'ies'}, "
               f"skipped {report['skipped']}.")
        if report["errors"]:
            msg += f" {len(report['errors'])} row(s) had problems: " + \
                "; ".join(report["errors"][:3])
        self.status_label.setText(msg)
        self.refresh()
        return report

    def _export_dialog(self, fmt: str) -> None:
        suffix = "json" if fmt == "json" else "csv"
        path, _ = QFileDialog.getSaveFileName(
            self, f"Export dictionary ({fmt.upper()})",
            f"geezflow-dictionary.{suffix}",
            f"{fmt.upper()} files (*.{suffix})")
        if path:
            self.export_to(fmt, path)

    def export_to(self, fmt: str, path: str | Path) -> Path:
        out = export_dictionary(self.dictionary, path, fmt=fmt)
        self.status_label.setText(f"Exported {fmt.upper()} to {out}.")
        return out

    # -- test area --------------------------------------------------------------
    def _run_test(self) -> None:
        word = self.test_edit.text().strip()
        if not word:
            self.test_results.setPlainText("")
            return
        lines = []
        expansion = self.dictionary.abbreviation_expansion(word)
        if expansion is not None:
            lines.append(
                f"Abbreviation “{word}” expands to exactly this:\n"
                f"    {expansion}\n"
                "(Accept the suggestion in the editor to insert it.)")
        suggestions = self.dictionary.suggestions_for(word)
        shown = [e for e in suggestions
                 if not (e["entry_type"] == "abbreviation"
                         and e["term"].casefold() == word.casefold())]
        if shown:
            lines.append("Suggestions:")
            for entry in shown:
                if entry["entry_type"] == "abbreviation":
                    lines.append(
                        f"  • {entry['term']}  →  {entry['expansion']} "
                        "(abbreviation)")
                elif entry["entry_type"] == "correction":
                    lines.append(
                        f"  • {entry['term']}  →  {entry['expansion']} "
                        "(correction — suggestion only, never automatic)")
                else:
                    lines.append(
                        f"  • {entry['term']} "
                        f"[{ENTRY_TYPE_LABELS[entry['entry_type']]}]")
        if not lines:
            lines.append(f"No match for “{word}” in your dictionary.")
        self.test_results.setPlainText("\n".join(lines))

    def retranslate(self, lang: str) -> None:
        self.lang = lang
        self.title_label.setText(tr(lang, "nav_dictionary"))
