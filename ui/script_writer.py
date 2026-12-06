"""Script Writer workspace (Phase 7).

A dedicated long-form writing workspace for video scripts. It REUSES
the Quick Typing editor component (:class:`ui.editor_page.EditorPage`)
— the same editor widget, the same undo history, find/replace,
autosave, keyboard and export code — instead of duplicating an
editor. The Script Writer only adds script-specific chrome around it:

* word-count goal with a live progress indicator (target set by the
  user, default 500 words, stored in settings);
* paragraph management: move the paragraph at the cursor up / down,
  split a paragraph at the cursor (both real, both undoable);
* autosave + document recovery: a script is a document in the
  ``documents`` table with workspace ``"script"``; the Scripts list
  shows saved scripts and reopens them;
* search/replace, TXT/DOCX export, focus mode and the on-screen
  keyboard toggle — all the embedded editor's own features;
* voice-typing insert: a button that opens Voice Typing; the result
  is inserted here (wired by the main window).

Honest scope: no AI script generation, no paid services, no
built-in script templates.
"""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from database.database import Database
from ui.editor_page import EditorPage
from ui.i18n import tr


def paragraph_spans(text: str) -> list[tuple[int, int]]:
    """(start, end) spans of the paragraphs in ``text``.

    A paragraph is a run of non-blank lines separated from the next
    by one or more blank lines — the same definition the editor's
    paragraph count uses. Spans exclude the blank-line separators.
    """
    spans = []
    pos = 0
    length = len(text)
    while pos < length:
        # Skip blank lines (the separator before this paragraph).
        while pos < length and text[pos] == "\n":
            pos += 1
        if pos >= length:
            break
        start = pos
        # A paragraph runs until a blank line (\n\n) or end of text.
        end = text.find("\n\n", pos)
        if end == -1:
            end = length
        else:
            end = end  # end is the first \n of the separator
        # Trim trailing single newlines inside the paragraph block.
        while end > start and text[end - 1] == "\n":
            end -= 1
        spans.append((start, end))
        pos = end
    return spans


class ScriptWriterPage(QWidget):
    """Script Writer workspace (replaces the Phase 7 placeholder)."""

    def __init__(self, db: Database, lang: str = "en",
                 on_focus_mode=None, on_open_voice=None, parent=None):
        super().__init__(parent)
        self.db = db
        self.lang = lang
        self.on_focus_mode = on_focus_mode
        self.on_open_voice = on_open_voice
        self._build_ui()
        self.refresh()
        self.retranslate(lang)

    # -- construction ---------------------------------------------------
    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 16, 20, 16)
        outer.setSpacing(10)

        self.title_label = QLabel()
        self.title_label.setObjectName("heading")
        outer.addWidget(self.title_label)

        # Script toolbar
        toolbar = QHBoxLayout()
        self.new_btn = QPushButton("New script")
        self.new_btn.clicked.connect(self.new_script)
        toolbar.addWidget(self.new_btn)
        self.goal_label = QLabel("Word goal:")
        toolbar.addWidget(self.goal_label)
        self.goal_spin = QSpinBox()
        self.goal_spin.setRange(10, 10000)
        self.goal_spin.setSingleStep(50)
        try:
            goal = int(self.db.get_setting("script_goal_words", "500"))
        except ValueError:
            goal = 500
        self.goal_spin.setValue(goal)
        self.goal_spin.valueChanged.connect(self._goal_changed)
        toolbar.addWidget(self.goal_spin)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setMinimumWidth(160)
        toolbar.addWidget(self.progress_bar, 1)
        self.progress_label = QLabel("0 / 500 words (0%)")
        toolbar.addWidget(self.progress_label)
        toolbar.addStretch(1)
        outer.addLayout(toolbar)

        # Paragraph + workspace actions
        actions = QHBoxLayout()
        self.move_up_btn = QPushButton("↑ Move paragraph up")
        self.move_up_btn.clicked.connect(lambda: self.move_paragraph(-1))
        actions.addWidget(self.move_up_btn)
        self.move_down_btn = QPushButton("↓ Move paragraph down")
        self.move_down_btn.clicked.connect(lambda: self.move_paragraph(1))
        actions.addWidget(self.move_down_btn)
        self.split_btn = QPushButton("Split paragraph at cursor")
        self.split_btn.clicked.connect(self.split_paragraph)
        actions.addWidget(self.split_btn)
        self.find_btn = QPushButton("Find / Replace…")
        self.find_btn.clicked.connect(self._show_find_bar)
        actions.addWidget(self.find_btn)
        self.focus_btn = QPushButton("Focus mode")
        self.focus_btn.setCheckable(True)
        self.focus_btn.toggled.connect(self._toggle_focus)
        actions.addWidget(self.focus_btn)
        self.voice_btn = QPushButton("🎤 Voice typing…")
        self.voice_btn.clicked.connect(self._open_voice)
        actions.addWidget(self.voice_btn)
        self.export_txt_btn = QPushButton("Export TXT")
        self.export_txt_btn.clicked.connect(self._export_txt_dialog)
        actions.addWidget(self.export_txt_btn)
        self.export_docx_btn = QPushButton("Export DOCX")
        self.export_docx_btn.clicked.connect(self._export_docx_dialog)
        actions.addWidget(self.export_docx_btn)
        actions.addStretch(1)
        outer.addLayout(actions)

        # The shared editor (Quick Typing's EditorPage), workspace="script".
        self.editor_page = EditorPage(
            self.db, self.lang, on_focus_mode=self.on_focus_mode,
            workspace="script")
        self.editor_page.counts_changed.connect(self._on_counts)
        outer.addWidget(self.editor_page, 1)

        # Saved scripts (recovery: autosaved scripts appear here).
        self.scripts_label = QLabel("Saved scripts:")
        outer.addWidget(self.scripts_label)
        self.scripts_list = QListWidget()
        self.scripts_list.setMaximumHeight(90)
        self.scripts_list.itemClicked.connect(self._open_script_item)
        outer.addWidget(self.scripts_list)

    # -- state ------------------------------------------------------------
    def refresh(self) -> None:
        """Re-read settings + the saved-scripts list."""
        self.editor_page.refresh()
        self.scripts_list.clear()
        for doc in self.db.list_documents(limit=20, workspace="script"):
            item = QListWidgetItem(
                f"{doc['title']}  ({doc['updated_at'][:10]})")
            item.setData(Qt.UserRole, doc["id"])
            self.scripts_list.addItem(item)

    def _on_counts(self, words: int, chars: int, paras: int) -> None:
        goal = self.goal_spin.value()
        pct = min(100, int(words / goal * 100)) if goal else 0
        self.progress_bar.setValue(pct)
        self.progress_label.setText(f"{words} / {goal} words ({pct}%)")

    def _goal_changed(self, value: int) -> None:
        self.db.set_setting("script_goal_words", str(value))
        words, _, _ = self.editor_page.update_counts()
        self._on_counts(words, 0, 0)

    # -- documents ----------------------------------------------------------
    def new_script(self) -> bool:
        return self.editor_page.new_document()

    def open_script(self, doc_id: int) -> bool:
        ok = self.editor_page.open_document(doc_id)
        if ok:
            self.refresh()
        return ok

    def _open_script_item(self, item: QListWidgetItem) -> None:
        doc_id = item.data(Qt.UserRole)
        if doc_id is not None:
            self.open_script(doc_id)

    def save_script(self) -> int | None:
        """Save the open script now (also runs via autosave)."""
        doc_id = self.editor_page.save()
        self.refresh()
        return doc_id

    # -- paragraph management ----------------------------------------------
    def move_paragraph(self, direction: int) -> bool:
        """Move the paragraph at the cursor up (-1) or down (+1).

        Swaps the paragraph's text with its neighbour, keeping the
        blank-line separators. One undo step. Returns False when
        there is no paragraph to swap with (first / last).
        """
        from PySide6.QtGui import QTextCursor
        editor = self.editor_page.editor
        text = editor.toPlainText()
        spans = paragraph_spans(text)
        if len(spans) < 2:
            return False
        cursor_pos = editor.textCursor().position()
        index = None
        for i, (start, end) in enumerate(spans):
            if start <= cursor_pos <= end:
                index = i
                break
        if index is None:
            # Cursor is on a blank separator line: take the paragraph
            # before it, if any.
            index = next((i for i, (s, e) in enumerate(spans)
                          if e < cursor_pos), None)
            if index is None:
                return False
        target = index + direction
        if target < 0 or target >= len(spans):
            return False
        paras = [text[s:e] for (s, e) in spans]
        paras[index], paras[target] = paras[target], paras[index]
        new_text = "\n\n".join(paras)
        # Preserve any trailing blank lines the original text had.
        trailing = len(text) - len(text.rstrip("\n"))
        if trailing:
            new_text += "\n" * trailing
        # One edit block = one undo step. Signals stay on so the
        # editor marks the document dirty and autosave picks it up.
        cursor = editor.textCursor()
        cursor.beginEditBlock()
        cursor.select(QTextCursor.Document)
        cursor.insertText(new_text)
        cursor.endEditBlock()
        # Put the cursor at the start of the moved paragraph.
        new_spans = paragraph_spans(new_text)
        if 0 <= target < len(new_spans):
            cursor.setPosition(new_spans[target][0])
            editor.setTextCursor(cursor)
        editor.setFocus()
        return True

    def split_paragraph(self) -> bool:
        """Split the paragraph at the cursor into two paragraphs
        (inserts a blank line). One undo step; always succeeds when
        the cursor is inside text."""
        editor = self.editor_page.editor
        cursor = editor.textCursor()
        cursor.beginEditBlock()
        cursor.insertText("\n\n")
        cursor.endEditBlock()
        editor.setTextCursor(cursor)
        editor.setFocus()
        return True

    # -- editor features, surfaced -------------------------------------------
    def _show_find_bar(self) -> None:
        self.editor_page.toggle_find_bar()

    def _toggle_focus(self, enabled: bool) -> None:
        self.editor_page.set_focus_mode(enabled)

    def _open_voice(self) -> None:
        if self.on_open_voice:
            self.on_open_voice()

    def _export_txt_dialog(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Export script (TXT)",
            self.editor_page.current_title(), "Text files (*.txt)")
        if path:
            self.editor_page.export_txt(path)

    def _export_docx_dialog(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Export script (DOCX)",
            self.editor_page.current_title(), "Word documents (*.docx)")
        if path:
            if not path.lower().endswith(".docx"):
                path += ".docx"
            self.editor_page.export_docx(path)

    def insert_text_at_cursor(self, text: str) -> None:
        """Insert voice-typed text at the script cursor."""
        self.editor_page.insert_text_at_cursor(text)

    def retranslate(self, lang: str) -> None:
        self.lang = lang
        self.title_label.setText(tr(lang, "nav_script_writer"))
        self.editor_page.retranslate(lang)
