"""Quick Typing editor workspace (Phase 2).

A real editor on QPlainTextEdit: English and Amharic (Ethiopic Unicode)
typing, undo/redo, find and replace, live word/character/paragraph
counts, debounced autosave into the ``documents`` table, adjustable
font size and line spacing, focus mode, TXT/DOCX export, and a docked
on-screen keyboard (plus a floating one).

Performance: QPlainTextEdit handles long documents natively; counts are
computed on a 150 ms debounce timer (never per keystroke on the full
text), autosave is a single-shot timer, and line-spacing reformatting
runs only when the user changes the spacing — never while typing.
"""

import re
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtGui import QTextBlockFormat, QTextCharFormat, QTextCursor, QTextDocument
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from app.configuration import count_debounce_ms, effective_autosave_interval_seconds
from database.database import Database
from engine.dictionary import PersonalDictionary
from engine.keyboard.engine import KeyboardEngine
from ui.i18n import tr
from ui.keyboard_widget import FloatingKeyboardWindow, OnScreenKeyboard

# A word for suggestion / autocorrect purposes: letters only
# (Latin + Ethiopic), so digits and punctuation end a word.
_WORD_RE = re.compile(r"[A-Za-z\u1200-\u137F]+")

# Phase 8: how far back a per-keystroke scan may look. The word
# before the cursor and the word an autocorrect boundary just
# finished can never be further back than this in practice (a
# single word longer than 512 characters is pathological); capping
# the scan keeps typing O(1) instead of O(document) — the old code
# ran ``toPlainText()`` + a full-text regex on every keystroke,
# which cost ~130 ms per key on a 1 MB document (measured).
_WORD_SCAN_WINDOW = 512


class _EditorTextEdit(QPlainTextEdit):
    """The editor widget, with undo/redo routed through the page.

    Phase 8: a programmatic ``editor.undo()`` used to bypass the
    autocorrect-undo suppression (only the key/button handlers set
    the flag). Overriding ``undo()``/``redo()`` here puts the
    suppression in the undo path itself, so every caller — toolbar,
    keyboard shortcut, or programmatic — is covered. (Qt's own
    Ctrl+Z handling calls the C++ slot directly, so the event
    filter still sets the flag for key presses too.)
    """

    def __init__(self, page, parent=None):
        super().__init__(parent)
        self._page = page

    def undo(self):  # noqa: N802 - Qt naming
        self._page._suppress_autocorrect_once = True
        super().undo()

    def redo(self):  # noqa: N802 - Qt naming
        self._page._suppress_autocorrect_once = True
        super().redo()


def count_words(text: str) -> int:
    return len(text.split())


def count_chars(text: str) -> int:
    return len(text)


def count_paragraphs(text: str) -> int:
    """Paragraphs = blocks separated by one or more blank lines."""
    if not text.strip():
        return 0
    return len([b for b in re.split(r"\n\s*\n", text.strip()) if b.strip()])


class EditorPage(QWidget):
    """Quick Typing workspace. Owns one open document at a time."""

    counts_changed = Signal(int, int, int)   # words, chars, paragraphs
    autosaved = Signal(str)                  # "HH:MM" (or "" when off)
    document_saved = Signal(int)             # doc id just saved
    focus_mode_changed = Signal(bool)
    open_requested = Signal()                # user asked to open a document
    keyboard_visibility_changed = Signal(bool)  # docked keyboard shown/hidden

    def __init__(self, db: Database, lang: str = "en",
                 on_focus_mode=None, parent=None,
                 workspace: str = "quick_typing"):
        super().__init__(parent)
        self.db = db
        self.lang = lang
        self.on_focus_mode = on_focus_mode
        self.workspace = workspace
        self.doc_id: int | None = None
        self._dirty = False
        self._focus_mode = False
        self._floating: FloatingKeyboardWindow | None = None
        # Phase 7: the user's personal dictionary. Every suggestion /
        # expansion / correction below comes from the user's own
        # entries — there is no built-in wordlist.
        self.dictionary = PersonalDictionary(db)
        self._suggestion_range: tuple[int, int] | None = None
        self._applying_correction = False
        # Set when the user undoes/redoes (Ctrl+Z / Ctrl+Y or the
        # toolbar buttons): the next text change is the undo itself,
        # and autocorrect must NOT immediately re-apply the correction
        # it just undid — otherwise Ctrl+Z could never restore the
        # original text.
        self._suppress_autocorrect_once = False
        # Physical-keyboard composition (Phase 4): the editor's own
        # engine instance, separate from the on-screen keyboard's, so
        # typed keys compose through the same phonetic rules. The
        # pending syllable is shown inline as underlined text.
        self.physical_engine = KeyboardEngine(
            db.get_setting("keyboard_layout", "amharic_phonetic"))
        self._pending_pos: int | None = None
        self._pending_len = 0
        # Test seam: replace with a callable(title, text) -> bool.
        self.confirm_handler = self._ask_discard
        self._build_ui()
        self.editor.installEventFilter(self)
        self._apply_settings()
        self.new_document()
        self.retranslate(lang)

    # -- construction ---------------------------------------------------
    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 16, 20, 16)
        outer.setSpacing(10)

        # Title + toolbar
        top = QHBoxLayout()
        self.title_edit = QLineEdit()
        self.title_edit.setMinimumWidth(180)
        top.addWidget(self.title_edit, 1)

        self.new_btn = QPushButton()
        self.new_btn.clicked.connect(self.new_document)
        top.addWidget(self.new_btn)
        self.open_btn = QPushButton()
        self.open_btn.clicked.connect(lambda: self.open_requested.emit())
        top.addWidget(self.open_btn)
        self.save_btn = QPushButton()
        self.save_btn.clicked.connect(self.save)
        top.addWidget(self.save_btn)
        self.save_as_btn = QPushButton()
        self.save_as_btn.clicked.connect(self._save_as_dialog)
        top.addWidget(self.save_as_btn)
        self.export_txt_btn = QPushButton()
        self.export_txt_btn.clicked.connect(self._export_txt_dialog)
        top.addWidget(self.export_txt_btn)
        self.export_docx_btn = QPushButton()
        self.export_docx_btn.clicked.connect(self._export_docx_dialog)
        top.addWidget(self.export_docx_btn)
        outer.addLayout(top)

        # Format toolbar
        fmt = QHBoxLayout()
        self.font_label = QLabel()
        fmt.addWidget(self.font_label)
        self.font_spin = QSpinBox()
        self.font_spin.setRange(10, 28)
        self.font_spin.setValue(14)
        self.font_spin.valueChanged.connect(self._font_size_changed)
        fmt.addWidget(self.font_spin)
        self.spacing_label = QLabel()
        fmt.addWidget(self.spacing_label)
        self.spacing_combo = QComboBox()
        for value in ("1.0", "1.15", "1.5", "2.0"):
            self.spacing_combo.addItem(value, float(value))
        self.spacing_combo.currentIndexChanged.connect(self._spacing_changed)
        fmt.addWidget(self.spacing_combo)
        self.undo_btn = QPushButton("↩")
        self.undo_btn.setToolTip("Undo (Ctrl+Z)")
        self.undo_btn.clicked.connect(self._undo)
        fmt.addWidget(self.undo_btn)
        self.redo_btn = QPushButton("↪")
        self.redo_btn.setToolTip("Redo (Ctrl+Y)")
        self.redo_btn.clicked.connect(self._redo)
        fmt.addWidget(self.redo_btn)
        self.find_btn = QPushButton()
        self.find_btn.clicked.connect(self._toggle_find_bar)
        fmt.addWidget(self.find_btn)
        self.focus_btn = QPushButton()
        self.focus_btn.setCheckable(True)
        self.focus_btn.toggled.connect(self.set_focus_mode)
        fmt.addWidget(self.focus_btn)
        fmt.addStretch(1)
        self.keyboard_toggle = QCheckBox()
        self.keyboard_toggle.toggled.connect(self._toggle_docked_keyboard)
        fmt.addWidget(self.keyboard_toggle)
        self.floating_btn = QPushButton()
        self.floating_btn.clicked.connect(self.show_floating_keyboard)
        fmt.addWidget(self.floating_btn)
        outer.addLayout(fmt)

        # Find / replace bar (hidden until Ctrl+F / Find button)
        self.find_bar = QWidget()
        find_layout = QHBoxLayout(self.find_bar)
        find_layout.setContentsMargins(0, 0, 0, 0)
        self.find_edit = QLineEdit()
        find_layout.addWidget(self.find_edit)
        self.replace_edit = QLineEdit()
        find_layout.addWidget(self.replace_edit)
        self.find_next_btn = QPushButton()
        self.find_next_btn.clicked.connect(lambda: self.find_next())
        find_layout.addWidget(self.find_next_btn)
        self.find_prev_btn = QPushButton()
        self.find_prev_btn.clicked.connect(lambda: self.find_previous())
        find_layout.addWidget(self.find_prev_btn)
        self.replace_btn = QPushButton()
        self.replace_btn.clicked.connect(self.replace_one)
        find_layout.addWidget(self.replace_btn)
        self.replace_all_btn = QPushButton()
        self.replace_all_btn.clicked.connect(self.replace_all)
        find_layout.addWidget(self.replace_all_btn)
        self.find_status = QLabel()
        find_layout.addWidget(self.find_status)
        self.find_bar.setVisible(False)
        outer.addWidget(self.find_bar)

        # Editor (Phase 8: _EditorTextEdit routes undo/redo through
        # the autocorrect-undo suppression — see the class above).
        self.editor = _EditorTextEdit(self)
        self.editor.setPlaceholderText("")
        self.editor.textChanged.connect(self._on_text_changed)
        outer.addWidget(self.editor, 1)

        # Docked on-screen keyboard
        self.keyboard = OnScreenKeyboard()
        self.keyboard.insert_text.connect(self._insert_keyboard_text)
        self.keyboard.delete_requested.connect(self._delete_keyboard_char)
        self.keyboard.cursor_move_requested.connect(self._move_cursor)
        outer.addWidget(self.keyboard)

        # Bottom status line (page-local; main window mirrors the counts)
        status = QHBoxLayout()
        self.counts_label = QLabel()
        status.addWidget(self.counts_label)
        self.suggestion_hint = QLabel()
        self.suggestion_hint.setObjectName("muted")
        status.addWidget(self.suggestion_hint)
        status.addStretch(1)
        self.save_status_label = QLabel()
        self.save_status_label.setObjectName("muted")
        status.addWidget(self.save_status_label)
        outer.addLayout(status)

        # Phase 7: suggestion popup (word completions + abbreviation
        # expansions from the personal dictionary). It only ever
        # *offers* — nothing is inserted until the user accepts with
        # Tab or Enter. Qt.Popup so a click elsewhere dismisses it.
        from PySide6.QtWidgets import QListWidget
        self.suggestion_popup = QListWidget(self.editor)
        self.suggestion_popup.setWindowFlags(Qt.Popup)
        self.suggestion_popup.setVisible(False)
        self.suggestion_popup.itemClicked.connect(
            lambda _item: self.accept_suggestion())

        # Debounced timers: counts (150 ms) and autosave (interval setting).
        self._count_timer = QTimer(self)
        self._count_timer.setSingleShot(True)
        self._count_timer.setInterval(150)
        self._count_timer.timeout.connect(self.update_counts)
        self._autosave_timer = QTimer(self)
        self._autosave_timer.setSingleShot(True)
        self._autosave_timer.timeout.connect(self.autosave_now)

    # -- settings --------------------------------------------------------
    def _apply_settings(self) -> None:
        # Phase 8: live-count debounce follows Low-memory mode
        # (150 ms normally, 500 ms in Low-memory mode).
        self._count_timer.setInterval(count_debounce_ms(self.db))
        layout = self.db.get_setting("keyboard_layout", "amharic_phonetic")
        if self.physical_engine.layout != layout:
            self.set_input_language(layout)
        elif self.keyboard.engine.layout != layout:
            self.keyboard.set_layout(layout)
        size = self.db.get_setting("keyboard_size", "medium")
        self.keyboard.set_key_size(size)
        visible = self.db.get_setting("keyboard_visible", "true") == "true"
        self.keyboard_toggle.blockSignals(True)
        self.keyboard_toggle.setChecked(visible)
        self.keyboard_toggle.blockSignals(False)
        self.keyboard.setVisible(visible)

    def refresh(self) -> None:
        """Re-read settings when the page is shown (layout/size/visibility)."""
        self._apply_settings()

    # -- document handling ------------------------------------------------
    @property
    def is_dirty(self) -> bool:
        return self._dirty

    def current_title(self) -> str:
        title = self.title_edit.text().strip()
        return title or tr(self.lang, "editor_title_placeholder")

    def new_document(self) -> bool:
        """Start a blank document. Returns False if the user cancelled."""
        if self._dirty and not self.confirm_handler(
                tr(self.lang, "editor_discard_title"),
                tr(self.lang, "editor_discard_text",
                   title=self.current_title())):
            return False
        self.doc_id = None
        self.title_edit.setText("")
        self.editor.blockSignals(True)
        self.editor.setPlainText("")
        self.editor.blockSignals(False)
        self._dirty = False
        self.update_counts()
        self._set_save_status(tr(self.lang, "editor_no_document"))
        return True

    def open_document(self, doc_id: int) -> bool:
        """Load a document from the DB into the editor."""
        if self._dirty and not self.confirm_handler(
                tr(self.lang, "editor_discard_title"),
                tr(self.lang, "editor_discard_text",
                   title=self.current_title())):
            return False
        doc = self.db.get_document(doc_id)
        if doc is None:
            return False
        self.doc_id = doc["id"]
        self.title_edit.setText(doc["title"])
        self.editor.blockSignals(True)
        self.editor.setPlainText(doc["content"])
        self.editor.blockSignals(False)
        self._dirty = False
        self.update_counts()
        self.db.log_activity("Document opened", doc["title"])
        return True

    def save(self) -> int | None:
        """Save the open document (creates it on first save)."""
        title = self.current_title()
        content = self.editor.toPlainText()
        if self.doc_id is None:
            self.doc_id = self.db.create_document(
                title, content=content, workspace=self.workspace)
            self.db.log_activity("Document created", title)
        else:
            self.db.update_document(self.doc_id, title=title, content=content)
        self._dirty = False
        now = datetime.now().strftime("%H:%M")
        self._set_save_status(tr(self.lang, "editor_saved", time=now))
        self.document_saved.emit(self.doc_id)
        return self.doc_id

    def _save_as_dialog(self) -> None:
        title, ok = QInputDialog.getText(
            self, tr(self.lang, "editor_save_as"), self.current_title())
        if ok and title.strip():
            self.save_as_with_title(title.strip())

    def save_as_with_title(self, title: str) -> int:
        """Save a copy under a new title; the copy becomes the open document."""
        self.title_edit.setText(title)
        self.doc_id = self.db.create_document(
            title, content=self.editor.toPlainText(),
            workspace=self.workspace)
        self._dirty = False
        self.db.log_activity("Document created", title)
        now = datetime.now().strftime("%H:%M")
        self._set_save_status(tr(self.lang, "editor_saved", time=now))
        self.document_saved.emit(self.doc_id)
        return self.doc_id

    def rename_current(self, new_title: str) -> bool:
        if self.doc_id is None or not new_title.strip():
            return False
        self.title_edit.setText(new_title.strip())
        return self.db.update_document(self.doc_id, title=new_title.strip())

    # -- autosave ---------------------------------------------------------
    def _on_text_changed(self) -> None:
        self._dirty = True
        self._count_timer.start()
        self._set_save_status(tr(self.lang, "editor_unsaved"))
        if self.db.get_setting("autosave", "true") == "true":
            # Phase 8: Low-memory mode floors the interval at 60 s
            # (fewer disk writes); otherwise the user's setting.
            interval = effective_autosave_interval_seconds(self.db)
            self._autosave_timer.start(max(1, interval) * 1000)
        if not self._applying_correction:
            # Phase 7: opt-in autocorrect first (it may rewrite the
            # word just finished), then refresh the suggestion popup
            # for the word now being typed. Both are no-ops when the
            # dictionary is empty or the features are off.
            if self._suppress_autocorrect_once:
                # This change is an undo/redo, not fresh typing:
                # skip autocorrect once so an undone correction
                # stays undone.
                self._suppress_autocorrect_once = False
            else:
                self._maybe_autocorrect()
            self._update_suggestions()

    def autosave_now(self) -> int | None:
        """Write the current text to the DB immediately (debounce flush).

        Creates the document on first autosave, so an autosaved draft is
        recoverable from the document manager even if the app closes.
        Returns the doc id, or None when autosave is off / nothing to save.
        """
        if self.db.get_setting("autosave", "true") != "true":
            return None
        if not self._dirty and self.doc_id is not None:
            return self.doc_id
        doc_id = self.save()
        if doc_id is not None:
            now = datetime.now().strftime("%H:%M")
            self._set_save_status(tr(self.lang, "editor_autosaved", time=now))
            self.autosaved.emit(now)
        return doc_id

    def _set_save_status(self, text: str) -> None:
        self.save_status_label.setText(text)
        if self.db.get_setting("notifications", "true") != "true":
            return  # notifications off: page label still updates, nothing else

    # -- Phase 7: dictionary suggestions + opt-in autocorrect ----------
    def _current_word_range(self) -> tuple[int, int, str] | None:
        """(start, end, word) for the word immediately before the
        cursor, or None when the cursor is not right after a word.

        Phase 8: block-local, not whole-document. A word cannot
        span a line break, so the word before the cursor is always
        inside the cursor's block; scanning only the tail of that
        block (at most ``_WORD_SCAN_WINDOW`` characters) keeps this
        O(1) however long the document is. The old implementation
        ran ``toPlainText()`` + a regex over every word before the
        cursor on each keystroke (~130 ms on a 1 MB document).
        """
        cursor = self.editor.textCursor()
        pos_in_block = cursor.positionInBlock()
        if pos_in_block == 0:
            return None
        block_text = cursor.block().text()
        before = block_text[:pos_in_block]
        tail = before[-_WORD_SCAN_WINDOW:]
        candidates = [m for m in _WORD_RE.finditer(tail)]
        if not candidates:
            return None
        last = candidates[-1]
        if last.end() != len(tail):
            return None
        start_in_block = pos_in_block - len(tail) + last.start()
        block_start = cursor.block().position()
        return (block_start + start_in_block,
                block_start + pos_in_block, last.group(0))

    def _update_suggestions(self) -> None:
        """Show the suggestion popup for the word being typed.

        Only while the editor is being typed in and the word is at
        least 2 characters: completions from the personal dictionary
        (prefix match) plus an abbreviation expansion when the word
        matches an abbreviation exactly. The popup only ever
        *offers* — the text does not change until the user accepts
        with Tab/Enter. (No focus check: offscreen the editor never
        reports focus, and key events still arrive; a programmatic
        setPlainText of a matching word may also pop the list up,
        which is harmless — accepting is always explicit.)
        """
        self._hide_suggestions(keep_hint=False)
        found = self._current_word_range()
        if found is None:
            return
        start, end, word = found
        if len(word) < 2:
            return
        suggestions = self.dictionary.suggestions_for(word)
        if not suggestions:
            return
        self._suggestion_range = (start, end)
        self.suggestion_popup.clear()
        for entry in suggestions:
            if entry["entry_type"] == "abbreviation":
                label = f"{entry['term']}  →  {entry['expansion']}"
                item_text = entry["expansion"]
            elif entry["entry_type"] == "correction":
                label = (f"{entry['term']}  →  {entry['expansion']} "
                         "(correction)")
                item_text = entry["expansion"]
            else:
                label = entry["term"]
                item_text = entry["term"]
            from PySide6.QtWidgets import QListWidgetItem
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, item_text)
            self.suggestion_popup.addItem(item)
        self.suggestion_popup.setCurrentRow(0)
        first = suggestions[0]
        if first["entry_type"] == "abbreviation":
            self.suggestion_hint.setText(
                f"Tab: expand “{first['term']}” → “{first['expansion']}”")
        else:
            self.suggestion_hint.setText(
                f"Tab: complete to “{first['term']}”")
        rect = self.editor.cursorRect()
        pos = self.editor.mapToGlobal(rect.bottomLeft())
        self.suggestion_popup.move(pos)
        self.suggestion_popup.resize(max(260, rect.width() + 200), 120)
        self.suggestion_popup.setVisible(True)

    def _hide_suggestions(self, keep_hint: bool = False) -> None:
        self.suggestion_popup.setVisible(False)
        self._suggestion_range = None
        if not keep_hint:
            self.suggestion_hint.setText("")

    def accept_suggestion(self) -> bool:
        """Insert the highlighted suggestion, replacing the current
        word. One undo step, so Ctrl+Z restores the typed word.
        Returns False when there is nothing to accept."""
        if (not self.suggestion_popup.isVisible()
                or self._suggestion_range is None):
            return False
        item = self.suggestion_popup.currentItem()
        if item is None:
            return False
        replacement = item.data(Qt.UserRole)
        if not replacement:
            return False
        start, end = self._suggestion_range
        cursor = self.editor.textCursor()
        cursor.beginEditBlock()
        cursor.setPosition(start)
        cursor.setPosition(end, QTextCursor.KeepAnchor)
        cursor.insertText(replacement)
        cursor.endEditBlock()
        self.editor.setTextCursor(cursor)
        self._hide_suggestions()
        self.editor.setFocus()
        return True

    def _maybe_autocorrect(self) -> None:
        """Opt-in autocorrect (Settings toggle, default OFF).

        Only when the setting is on, only for the user's own
        correction rules, only at a word boundary (space / newline
        just typed): the word just finished is replaced by its
        corrected form as ONE undo step, so Ctrl+Z restores the
        original text immediately. When the setting is off (the
        default) nothing here ever changes the text.
        """
        if self.db.get_setting("autocorrect", "false") != "true":
            return
        # Phase 8: tail-only, not whole-document. The old code ran
        # ``toPlainText()`` + a full-text regex on every keystroke
        # whenever autocorrect was on. The trigger is the document's
        # last character (a space, or the implicit paragraph break
        # ``\\u2029`` that ``toPlainText()`` renders as ``\\n``), and
        # the word just finished is in the last few hundred
        # characters at most — so read only that tail.
        doc = self.editor.document()
        char_count = doc.characterCount()
        if char_count <= 1:
            return
        last_char = doc.characterAt(char_count - 2)
        if last_char not in (" ", "\n", "\u2029"):
            return
        tail_start = max(0, char_count - 1 - _WORD_SCAN_WINDOW)
        tail_cursor = QTextCursor(doc)
        tail_cursor.setPosition(tail_start)
        tail_cursor.setPosition(char_count - 1, QTextCursor.KeepAnchor)
        tail = tail_cursor.selectedText().replace("\u2029", "\n")
        match = re.search(r"([A-Za-z\u1200-\u137F]+)[ \n]$", tail)
        if not match:
            return
        word = match.group(1)
        corrected = self.dictionary.correct_word(word)
        if corrected is None or corrected == word:
            return
        start = tail_start + match.start(1)
        end = tail_start + match.end(1)
        self._applying_correction = True
        try:
            cursor = self.editor.textCursor()
            cursor.beginEditBlock()
            cursor.setPosition(start)
            cursor.setPosition(end, QTextCursor.KeepAnchor)
            cursor.insertText(corrected)
            cursor.endEditBlock()
            # Put the cursor back after the boundary character
            # (end of document = characterCount - 1, the implicit
            # paragraph break excluded).
            cursor.setPosition(self.editor.document().characterCount() - 1)
            self.editor.setTextCursor(cursor)
        finally:
            self._applying_correction = False

    def toggle_find_bar(self) -> None:
        """Show/hide the find/replace bar (public wrapper for reuse
        by the Script Writer, which embeds this editor)."""
        self._toggle_find_bar()

    # -- counts ------------------------------------------------------------
    def update_counts(self) -> tuple[int, int, int]:
        """Recompute counts from the current text (debounced, not per keystroke)."""
        text = self.editor.toPlainText()
        words, chars, paras = count_words(text), count_chars(text), count_paragraphs(text)
        self.counts_label.setText(
            f"{tr(self.lang, 'status_words')}: {words}   "
            f"{tr(self.lang, 'status_chars')}: {chars}   "
            f"{tr(self.lang, 'editor_status_paragraphs')}: {paras}")
        self.counts_changed.emit(words, chars, paras)
        return words, chars, paras

    # -- find / replace -----------------------------------------------------
    def _toggle_find_bar(self) -> None:
        self.find_bar.setVisible(not self.find_bar.isVisible())
        if self.find_bar.isVisible():
            self.find_edit.setFocus()
            selected = self.editor.textCursor().selectedText()
            if selected:
                self.find_edit.setText(selected)

    def find_next(self) -> bool:
        return self._find(direction="next")

    def find_previous(self) -> bool:
        return self._find(direction="previous")

    def _find(self, direction: str) -> bool:
        needle = self.find_edit.text()
        if not needle:
            return False
        flags = QTextDocument.FindFlags()
        if direction == "previous":
            flags = QTextDocument.FindFlag.FindBackward
        found = self.editor.find(needle, flags)
        if not found:  # wrap around once
            cursor = self.editor.textCursor()
            if direction == "previous":
                cursor.movePosition(QTextCursor.End)
            else:
                cursor.movePosition(QTextCursor.Start)
            self.editor.setTextCursor(cursor)
            found = self.editor.find(needle, flags)
        self.find_status.setText(
            "" if found else tr(self.lang, "editor_find_not_found"))
        return found

    def replace_one(self) -> bool:
        """Replace the current selection if it matches, then find next."""
        needle = self.find_edit.text()
        if not needle:
            return False
        cursor = self.editor.textCursor()
        if cursor.selectedText() == needle:
            cursor.insertText(self.replace_edit.text())
            self.editor.setTextCursor(cursor)
            self.find_next()
            return True
        return self.find_next()

    def replace_all(self) -> int:
        needle = self.find_edit.text()
        if not needle:
            return 0
        replacement = self.replace_edit.text()
        cursor = self.editor.textCursor()
        cursor.movePosition(QTextCursor.Start)
        self.editor.setTextCursor(cursor)
        count = 0
        while self.editor.find(needle):
            self.editor.textCursor().insertText(replacement)
            count += 1
            if count > 100_000:  # safety net against pathological loops
                break
        self.find_status.setText(tr(self.lang, "editor_replaced", count=count))
        return count

    # -- formatting ---------------------------------------------------------
    def _font_size_changed(self, size: int) -> None:
        font = self.editor.font()
        font.setPointSize(size)
        self.editor.setFont(font)

    def _spacing_changed(self, _index: int) -> None:
        factor = self.spacing_combo.currentData() or 1.0
        self.set_line_spacing(float(factor))

    def set_line_spacing(self, factor: float) -> None:
        """Apply line spacing to all blocks (user action only, not per keystroke)."""
        doc = self.editor.document()
        block = doc.begin()
        while block.isValid():
            fmt = QTextBlockFormat()
            fmt.setLineHeight(
                float(factor * 100),
                QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
            cursor = QTextCursor(block)
            cursor.setBlockFormat(fmt)
            block = block.next()

    def _undo(self) -> None:
        self._suppress_autocorrect_once = True
        self.editor.undo()

    def _redo(self) -> None:
        self._suppress_autocorrect_once = True
        self.editor.redo()

    # -- focus mode -----------------------------------------------------------
    def set_focus_mode(self, enabled: bool) -> None:
        self._focus_mode = enabled
        self.focus_btn.setChecked(enabled)
        self.focus_btn.setText(tr(self.lang, "editor_exit_focus")
                               if enabled else tr(self.lang, "editor_focus_mode"))
        self.focus_mode_changed.emit(enabled)
        if self.on_focus_mode:
            self.on_focus_mode(enabled)

    # -- keyboard ---------------------------------------------------------------
    def _toggle_docked_keyboard(self, checked: bool) -> None:
        self.keyboard.setVisible(checked)
        self.db.set_setting("keyboard_visible", "true" if checked else "false")
        self.keyboard_visibility_changed.emit(checked)

    def _insert_keyboard_text(self, text: str) -> None:
        self.insert_text_at_cursor(text)

    def insert_text_at_cursor(self, text: str) -> None:
        """Insert text at the editor cursor (voice typing, keyboard)."""
        self.editor.insertPlainText(text)
        self.editor.setFocus()

    def _delete_keyboard_char(self) -> None:
        cursor = self.editor.textCursor()
        cursor.deletePreviousChar()
        self.editor.setTextCursor(cursor)
        self.editor.setFocus()

    def _move_cursor(self, direction: str) -> None:
        cursor = self.editor.textCursor()
        op = {"Left": QTextCursor.Left, "Right": QTextCursor.Right,
              "Up": QTextCursor.Up, "Down": QTextCursor.Down}[direction]
        cursor.movePosition(op)
        self.editor.setTextCursor(cursor)
        self.editor.setFocus()

    def show_floating_keyboard(self) -> None:
        if self._floating is None:
            self._floating = FloatingKeyboardWindow(
                layout=self.keyboard.engine.layout,
                size=self.db.get_setting("keyboard_size", "medium"))
            kb = self._floating.keyboard
            kb.insert_text.connect(self._insert_keyboard_text)
            kb.delete_requested.connect(self._delete_keyboard_char)
            kb.cursor_move_requested.connect(self._move_cursor)
        self._floating.show()
        self._floating.raise_()

    # -- input language ------------------------------------------------------
    def set_input_language(self, layout: str) -> None:
        """Switch the input language (physical keys + on-screen keys).

        Any pending syllable is committed into the text first, so a
        layout switch never loses what was being typed.
        """
        self._flush_pending_display()
        self.physical_engine.set_layout(layout)
        self.keyboard.set_layout(layout)
        if self._floating is not None:
            self._floating.set_layout(layout)

    # -- physical-keyboard composition (Phase 4) ------------------------------
    def eventFilter(self, watched, event):  # noqa: N802 - Qt naming
        if watched is self.editor and event.type() == QEvent.KeyPress:
            # Phase 7: Ctrl+Z / Ctrl+Y is an undo/redo, not typing —
            # mark it so autocorrect does not re-apply a correction
            # the undo just restored.
            if (event.modifiers() & Qt.ControlModifier
                    and event.key() in (Qt.Key_Z, Qt.Key_Y)):
                self._suppress_autocorrect_once = True
            # Phase 7: when the suggestion popup is open, Tab / Enter
            # accept the highlighted suggestion, Escape dismisses it,
            # Up / Down move in it — before any composition handling.
            if self.suggestion_popup.isVisible():
                key = event.key()
                if key in (Qt.Key_Tab, Qt.Key_Return, Qt.Key_Enter):
                    self.accept_suggestion()
                    return True
                if key == Qt.Key_Escape:
                    self._hide_suggestions()
                    return True
                if key == Qt.Key_Down:
                    row = min(self.suggestion_popup.count() - 1,
                              self.suggestion_popup.currentRow() + 1)
                    self.suggestion_popup.setCurrentRow(row)
                    return True
                if key == Qt.Key_Up:
                    row = max(0, self.suggestion_popup.currentRow() - 1)
                    self.suggestion_popup.setCurrentRow(row)
                    return True
            if self._handle_physical_key(event):
                return True
        return super().eventFilter(watched, event)

    def _handle_physical_key(self, event) -> bool:
        """Route a physical key press through the composition engine.

        Returns True when the key was consumed, False to let Qt handle
        it normally (English layout, shortcuts, keys with no text).
        """
        if self.physical_engine.layout == "english":
            return False  # English layout: Latin passes through unchanged
        mods = event.modifiers()
        if mods & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier):
            return False  # shortcuts (Ctrl+Z, Ctrl+F, ...) stay with Qt
        key = event.key()
        self._sync_pending_state()
        if key == Qt.Key_Backspace:
            return self._physical_backspace()
        if key in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down,
                   Qt.Key_Delete):
            # Cursor moves / delete are commit boundaries: flush the
            # pending syllable, then let Qt move/delete normally.
            self._flush_pending_display()
            return False
        if key == Qt.Key_Escape:
            self._flush_pending_display()
            return True
        if key == Qt.Key_Space:
            return self._physical_boundary("Space")
        if key in (Qt.Key_Return, Qt.Key_Enter):
            return self._physical_boundary("Enter")
        if key == Qt.Key_Tab:
            return self._physical_boundary("Tab")
        text = event.text()
        if not text:
            return False
        if text.isalpha() and text.isupper():
            # Shift or Caps Lock produced a capital: the engine takes
            # a one-shot Shift plus the lowercase key (its
            # capital-family key), e.g. Shift+S -> the ጸ family.
            self._type_physical_keys("Shift", text.lower())
        else:
            self._type_physical_keys(text)
        return True

    def _set_plain_format(self, cursor) -> None:
        """Clear underline from the cursor format (committed text is
        normal text; only the pending syllable is underlined)."""
        fmt = cursor.charFormat()
        fmt.setUnderlineStyle(QTextCharFormat.NoUnderline)
        cursor.setCharFormat(fmt)

    def _type_physical_keys(self, *keys: str) -> None:
        """Feed keys through the engine; insert committed text, show pending.

        One edit block per call, so each physical keystroke is a
        single undo step (committed text + pending display together).
        """
        cursor = self.editor.textCursor()
        cursor.beginEditBlock()
        self._remove_pending_display(cursor)
        for key in keys:
            self.physical_engine.press_key(key)
        committed = self.physical_engine.commit()
        if committed:
            self._set_plain_format(cursor)
            cursor.insertText(committed)
        self._show_pending_display(cursor)
        cursor.endEditBlock()
        self.editor.setTextCursor(cursor)

    def _physical_boundary(self, key: str) -> bool:
        """Space/Enter/Tab: flush pending first, then the boundary char."""
        cursor = self.editor.textCursor()
        cursor.beginEditBlock()
        self._remove_pending_display(cursor)
        self.physical_engine.press_key(key)
        committed = self.physical_engine.commit()
        if committed:
            self._set_plain_format(cursor)
            cursor.insertText(committed)
        cursor.endEditBlock()
        self.editor.setTextCursor(cursor)
        return True

    def _physical_backspace(self) -> bool:
        """Backspace steps through pending input first (engine rule).

        Returns True when the engine consumed a pending step (the
        editor deletes nothing), False when Qt should delete a
        character from the text.
        """
        if self.physical_engine.backspace():
            cursor = self.editor.textCursor()
            cursor.beginEditBlock()
            self._remove_pending_display(cursor)
            self._show_pending_display(cursor)
            cursor.endEditBlock()
            self.editor.setTextCursor(cursor)
            return True
        return False

    def _show_pending_display(self, cursor) -> None:
        """Insert the pending syllable at the cursor, underlined."""
        if not self.physical_engine.has_pending:
            return
        text = self.physical_engine.pending_text
        if not text:
            return
        self._pending_pos = cursor.position()
        fmt = QTextCharFormat()
        fmt.setUnderlineStyle(QTextCharFormat.SingleUnderline)
        cursor.insertText(text, fmt)
        self._pending_len = len(text)

    def _remove_pending_display(self, cursor) -> None:
        if self._pending_pos is None:
            return
        cursor.setPosition(self._pending_pos)
        cursor.movePosition(QTextCursor.Right, QTextCursor.KeepAnchor,
                            self._pending_len)
        cursor.removeSelectedText()
        self._pending_pos = None
        self._pending_len = 0

    def _flush_pending_display(self) -> None:
        """Commit the pending syllable into the text as normal text."""
        if self._pending_pos is None:
            return
        saved_pos = self.editor.textCursor().position()
        cursor = self.editor.textCursor()
        cursor.beginEditBlock()
        flushed = self.physical_engine.flush()
        start, length = self._pending_pos, self._pending_len
        self._remove_pending_display(cursor)
        if flushed:
            self._set_plain_format(cursor)
            cursor.insertText(flushed)
        cursor.endEditBlock()
        # Restore the user's cursor, adjusted for the replacement.
        if saved_pos <= start:
            new_pos = saved_pos
        elif saved_pos >= start + length:
            new_pos = saved_pos - length + len(flushed)
        else:
            new_pos = start + len(flushed)
        cursor.setPosition(new_pos)
        self.editor.setTextCursor(cursor)

    def _pending_display_intact(self) -> bool:
        # Phase 8: read only the pending span, not the whole
        # document — the old ``toPlainText()`` here ran on every
        # physical keystroke in the Amharic layout.
        if self._pending_pos is None:
            return True
        end = self._pending_pos + self._pending_len
        cursor = self.editor.textCursor()
        cursor.setPosition(self._pending_pos)
        cursor.setPosition(end, QTextCursor.KeepAnchor)
        return cursor.selectedText() == self.physical_engine.pending_text

    def _sync_pending_state(self) -> None:
        """Resync engine/display when the user moved or edited meanwhile.

        If the cursor moved away mid-composition, commit the pending
        syllable where it was typed and continue at the new cursor.
        If an undo removed the underlined pending text, drop the
        engine's pending input (the syllable no longer exists).
        """
        if self._pending_pos is None:
            return
        cursor_pos = self.editor.textCursor().position()
        if cursor_pos != self._pending_pos + self._pending_len:
            self._flush_pending_display()
            return
        if not self._pending_display_intact():
            self._pending_pos = None
            self._pending_len = 0
            self.physical_engine.set_layout(self.physical_engine.layout)

    # -- export -------------------------------------------------------------------
    def export_txt(self, path: str | Path) -> Path:
        path = Path(path)
        path.write_text(self.editor.toPlainText(), encoding="utf-8")
        return path

    def export_docx(self, path: str | Path) -> Path:
        from docx import Document as DocxDocument
        doc = DocxDocument()
        for block in self.editor.toPlainText().split("\n"):
            doc.add_paragraph(block)
        path = Path(path)
        doc.save(str(path))
        return path

    def _export_txt_dialog(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, tr(self.lang, "editor_export_txt"), self.current_title(),
            "Text files (*.txt)")
        if path:
            self.export_txt(path)
            self._set_save_status(tr(self.lang, "editor_export_saved", path=path))

    def _export_docx_dialog(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, tr(self.lang, "editor_export_docx"), self.current_title(),
            "Word documents (*.docx)")
        if path:
            if not path.lower().endswith(".docx"):
                path += ".docx"
            self.export_docx(path)
            self._set_save_status(tr(self.lang, "editor_export_saved", path=path))

    # -- helpers --------------------------------------------------------------------
    def _ask_discard(self, title: str, text: str) -> bool:
        answer = QMessageBox.question(
            self, title, text,
            QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Cancel)
        return answer == QMessageBox.Discard

    def retranslate(self, lang: str) -> None:
        self.lang = lang
        self.title_edit.setPlaceholderText(tr(lang, "editor_title_placeholder"))
        self.new_btn.setText(tr(lang, "editor_new"))
        self.open_btn.setText(tr(lang, "editor_open"))
        self.save_btn.setText(tr(lang, "editor_save"))
        self.save_as_btn.setText(tr(lang, "editor_save_as"))
        self.export_txt_btn.setText(tr(lang, "editor_export_txt"))
        self.export_docx_btn.setText(tr(lang, "editor_export_docx"))
        self.font_label.setText(tr(lang, "editor_font_size"))
        self.spacing_label.setText(tr(lang, "editor_line_spacing"))
        self.find_btn.setText(tr(lang, "editor_find"))
        self.focus_btn.setText(tr(lang, "editor_exit_focus")
                               if self._focus_mode
                               else tr(lang, "editor_focus_mode"))
        self.keyboard_toggle.setText(tr(lang, "editor_keyboard"))
        self.floating_btn.setText(tr(lang, "editor_floating_keyboard"))
        self.find_edit.setPlaceholderText(tr(lang, "editor_find"))
        self.replace_edit.setPlaceholderText(tr(lang, "editor_replace"))
        self.find_next_btn.setText(tr(lang, "editor_find_next"))
        self.find_prev_btn.setText(tr(lang, "editor_find_prev"))
        self.replace_btn.setText(tr(lang, "editor_replace_one"))
        self.replace_all_btn.setText(tr(lang, "editor_replace_all"))
        self.update_counts()
