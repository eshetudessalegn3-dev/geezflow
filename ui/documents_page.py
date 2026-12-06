"""Document manager (Phase 2): real CRUD on the ``documents`` table.

New, open, save-as (via the editor), rename, delete with confirmation,
search by title/content, and a recent-documents list. Opening a document
loads it into the Quick Typing editor through the ``on_open_document``
callback supplied by the main window. Autosaved drafts are ordinary
documents, so they appear here as soon as autosave writes them.
"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from database.database import Database
from ui.i18n import tr


class DocumentsPage(QWidget):
    def __init__(self, db: Database, lang: str = "en",
                 on_open_document=None, on_new_document=None, parent=None):
        super().__init__(parent)
        self.db = db
        self.lang = lang
        self.on_open_document = on_open_document
        self.on_new_document = on_new_document
        # Test seam: replace with a callable(title, text) -> bool.
        self.confirm_handler = self._ask_delete
        self._build_ui()
        self.retranslate(lang)
        self.refresh()

    # -- construction ---------------------------------------------------
    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 24, 28, 28)
        outer.setSpacing(12)

        self.title_label = QLabel()
        self.title_label.setObjectName("heading")
        outer.addWidget(self.title_label)

        self.search_edit = QLineEdit()
        self.search_edit.textChanged.connect(lambda _t: self.refresh())
        outer.addWidget(self.search_edit)

        self.list_widget = QListWidget()
        self.list_widget.itemDoubleClicked.connect(self._open_selected)
        outer.addWidget(self.list_widget, 1)

        self.empty_label = QLabel()
        self.empty_label.setObjectName("muted")
        self.empty_label.setWordWrap(True)
        outer.addWidget(self.empty_label)

        self.hint_label = QLabel()
        self.hint_label.setObjectName("muted")
        outer.addWidget(self.hint_label)

        row = QHBoxLayout()
        self.new_btn = QPushButton()
        self.new_btn.setObjectName("primaryButton")
        self.new_btn.clicked.connect(self._new_clicked)
        row.addWidget(self.new_btn)
        self.open_btn = QPushButton()
        self.open_btn.clicked.connect(self._open_selected)
        row.addWidget(self.open_btn)
        self.rename_btn = QPushButton()
        self.rename_btn.clicked.connect(self._rename_selected)
        row.addWidget(self.rename_btn)
        self.delete_btn = QPushButton()
        self.delete_btn.clicked.connect(self._delete_selected)
        row.addWidget(self.delete_btn)
        row.addStretch(1)
        outer.addLayout(row)

        self.status_label = QLabel()
        self.status_label.setObjectName("muted")
        outer.addWidget(self.status_label)

    # -- data ------------------------------------------------------------
    def refresh(self) -> None:
        query = self.search_edit.text()
        docs = self.db.search_documents(query, limit=100)
        self.list_widget.clear()
        for d in docs:
            item = QListWidgetItem(f"{d['title']}  ({d['updated_at'][:10]})")
            item.setData(Qt.UserRole, d["id"])
            self.list_widget.addItem(item)
        self.list_widget.setVisible(bool(docs))
        self.empty_label.setVisible(not docs)
        self.empty_label.setText(
            tr(self.lang, "docs_no_match") if query.strip()
            else tr(self.lang, "docs_empty"))

    def selected_doc_id(self) -> int | None:
        item = self.list_widget.currentItem()
        return item.data(Qt.UserRole) if item is not None else None

    # -- actions ----------------------------------------------------------
    def _new_clicked(self) -> None:
        if self.on_new_document:
            self.on_new_document()

    def _open_selected(self) -> None:
        doc_id = self.selected_doc_id()
        if doc_id is not None and self.on_open_document:
            self.on_open_document(doc_id)

    def open_document(self, doc_id: int) -> bool:
        """Open a document by id (used by the dashboard recents too)."""
        if self.db.get_document(doc_id) is None:
            return False
        if self.on_open_document:
            self.on_open_document(doc_id)
        return True

    def _rename_selected(self) -> None:
        doc_id = self.selected_doc_id()
        if doc_id is None:
            return
        doc = self.db.get_document(doc_id)
        if doc is None:
            return
        title, ok = QInputDialog.getText(
            self, tr(self.lang, "docs_rename_title"),
            tr(self.lang, "docs_rename_prompt"), text=doc["title"])
        if ok and title.strip():
            self.rename_document(doc_id, title.strip())

    def rename_document(self, doc_id: int, new_title: str) -> bool:
        """Rename a document; returns False for a missing doc/empty title."""
        if not new_title.strip() or self.db.get_document(doc_id) is None:
            return False
        ok = self.db.rename_document(doc_id, new_title.strip())
        if ok:
            self.db.log_activity("Document renamed", new_title.strip())
            self.refresh()
        return ok

    def _delete_selected(self) -> None:
        doc_id = self.selected_doc_id()
        if doc_id is not None:
            self.delete_document(doc_id)

    def delete_document(self, doc_id: int, confirm: bool = True) -> bool:
        """Delete a document after confirmation.

        Returns True only when the document was actually removed.
        ``confirm=False`` skips the dialog (used by tests and by callers
        that already confirmed); the button path always confirms.
        """
        doc = self.db.get_document(doc_id)
        if doc is None:
            return False
        if confirm and not self.confirm_handler(
                tr(self.lang, "docs_delete_title"),
                tr(self.lang, "docs_delete_text", title=doc["title"])):
            return False
        self.db.delete_document(doc_id)
        self.db.log_activity("Document deleted", doc["title"])
        self.status_label.setText(tr(self.lang, "docs_deleted"))
        self.refresh()
        return True

    # -- helpers ------------------------------------------------------------
    def _ask_delete(self, title: str, text: str) -> bool:
        answer = QMessageBox.question(
            self, title, text,
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        return answer == QMessageBox.Yes

    def retranslate(self, lang: str) -> None:
        self.lang = lang
        self.title_label.setText(tr(lang, "docs_title"))
        self.search_edit.setPlaceholderText(tr(lang, "docs_search_placeholder"))
        self.new_btn.setText(tr(lang, "docs_new"))
        self.open_btn.setText(tr(lang, "docs_open"))
        self.rename_btn.setText(tr(lang, "docs_rename"))
        self.delete_btn.setText(tr(lang, "docs_delete"))
        self.hint_label.setText(tr(lang, "docs_open_hint"))
        self.refresh()
