"""Keyboard nav page (Phase 3).

Shows the phonetic layout, a live test-typing area that demonstrates
pending vs committed output, and the layout selector. The test area has
its own on-screen keyboard wired to it, so the user can try the
composition engine here without opening a document.

System-wide typing (a global input method outside GeezFlow) is Phase 4
work and is honestly labelled as such on this page.
"""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from engine.keyboard.engine import KeyboardEngine
from ui.i18n import LAYOUT_NAMES, tr
from ui.keyboard_widget import OnScreenKeyboard

_ORDER_HEADERS = ["Key", "1st (+e)", "2nd (+u)", "3rd (+i)", "4th (+a)",
                  "5th (+ie)", "6th (bare)", "7th (+o)", "8th (+ua)"]

_REFERENCE_TEXT = (
    "How it works: type a consonant, then a vowel — le → ለ, lu → ሉ, "
    "li → ሊ, la → ላ, lie → ሌ, l → ል, lo → ሎ, lua → ሏ. "
    "Capitals give the emphatic families (Shift+T → ጠ, Shift+S → ጸ, "
    "Shift+C → ጨ, Shift+H → ሐ, Shift+N → ኘ, Shift+K → ኸ, Shift+Z → ዠ, "
    "Shift+P → ጰ). Digraphs: sh → ሸ, ch → ቸ, ny/gn → ኘ, zh → ዠ, "
    "ts → ጸ, tz → ፅ, ph → ጰ, ss → ሠ, hh → ኀ, kh → ኸ, th → ጠ, sz → ሠ.\n"
    "Apostrophe: ' after a consonant commits its 6th-order form and "
    "separates (l'e → ልእ); '' types one literal apostrophe.\n"
    "Punctuation: : → ፡, :: → ።, , → ፣, ,, → ፥, ; → ፤, :- → ፦, "
    ":+ → ፠, :# → ፨, ?? → ፧, << → «, >> → ». "
    "Numbers: #1 → ፩, #12 → ፲፪, #100 → ፻, #10000 → ፼; "
    "plain digits 0–9 stay Western. ;; types a literal ; and ## a literal #.\n"
    "A syllable stays pending (shown below the test area) while the next "
    "key could still extend it — li waits because lie is longer. Space, "
    "punctuation, Enter, Tab, Escape or Commit flushes it."
)


class KeyboardPage(QWidget):
    """Keyboard workspace: layout selector, live test area, reference."""

    def __init__(self, db, lang: str = "en", on_setting_change=None,
                 parent=None):
        super().__init__(parent)
        self.db = db
        self.lang = lang
        self.on_setting_change = on_setting_change
        self._build_ui()
        self.refresh()
        self.retranslate(lang)

    # -- construction ---------------------------------------------------
    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 28, 28, 28)
        outer.setSpacing(12)

        self.title_label = QLabel()
        self.title_label.setObjectName("heading")
        outer.addWidget(self.title_label)

        top = QHBoxLayout()
        self.layout_label = QLabel("Keyboard layout:")
        top.addWidget(self.layout_label)
        self.layout_combo = QComboBox()
        for key in ("amharic_phonetic", "english"):
            names = LAYOUT_NAMES[key]
            self.layout_combo.addItem(names.get("en", key), key)
        self.layout_combo.currentIndexChanged.connect(self._layout_picked)
        top.addWidget(self.layout_combo)
        top.addStretch(1)
        self.commit_btn = QPushButton("Commit pending")
        self.commit_btn.clicked.connect(self._commit_pending)
        top.addWidget(self.commit_btn)
        self.clear_btn = QPushButton("Clear test area")
        top.addWidget(self.clear_btn)
        outer.addLayout(top)

        self.hint_label = QLabel()
        self.hint_label.setWordWrap(True)
        self.hint_label.setObjectName("muted")
        outer.addWidget(self.hint_label)

        # Live test-typing area.
        self.test_edit = QPlainTextEdit()
        self.test_edit.setPlaceholderText(
            "Type here with the on-screen keyboard below — "
            "or click into it and use the keyboard to test composition.")
        self.test_edit.setMinimumHeight(90)
        outer.addWidget(self.test_edit)
        self.clear_btn.clicked.connect(self.test_edit.clear)

        status = QHBoxLayout()
        self.pending_label = QLabel("Pending: —")
        status.addWidget(self.pending_label)
        status.addStretch(1)
        self.committed_label = QLabel("Committed: —")
        status.addWidget(self.committed_label)
        outer.addLayout(status)

        # On-screen keyboard wired to the test area.
        self.keyboard = OnScreenKeyboard()
        self.keyboard.insert_text.connect(self._insert_keyboard_text)
        self.keyboard.delete_requested.connect(self._delete_keyboard_char)
        self.keyboard.cursor_move_requested.connect(self._move_cursor)
        self.keyboard.pending_changed.connect(self._on_pending_changed)
        outer.addWidget(self.keyboard)

        # Reference table: one row per consonant family, from the JSON.
        self.ref_label = QLabel("Fidel reference (from the layout file):")
        outer.addWidget(self.ref_label)
        self.ref_table = QTableWidget()
        self.ref_table.setColumnCount(len(_ORDER_HEADERS))
        self.ref_table.setHorizontalHeaderLabels(_ORDER_HEADERS)
        self.ref_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self._fill_reference_table()
        outer.addWidget(self.ref_table, 1)

        self.note_label = QLabel(
            "System-wide typing (using this keyboard in other apps) "
            "works through free Keyman for Windows: import "
            "keyboard_layouts/amharic/geezflow.kmn — see docs/phase4.md. "
            "UNVERIFIED on Windows: the generated keyboard has been "
            "compiled and rule-checked headlessly, but nobody has typed "
            "with it in Word/Notepad/Chrome yet. Inside GeezFlow, this "
            "keyboard works today.")
        self.note_label.setWordWrap(True)
        self.note_label.setObjectName("muted")
        outer.addWidget(self.note_label)

    def _fill_reference_table(self) -> None:
        engine = KeyboardEngine(layout="amharic_phonetic")
        layout = engine.layout_data
        families = layout.get("families", [])
        self.ref_table.setRowCount(len(families))
        for row, fam in enumerate(families):
            orders = fam.get("orders", {})
            cells = [fam["key"],
                     orders.get("e", ""), orders.get("u", ""),
                     orders.get("i", ""), orders.get("a", ""),
                     orders.get("ie", ""), orders.get("bare", ""),
                     orders.get("o", ""), orders.get("ua", "")]
            for col, value in enumerate(cells):
                self.ref_table.setItem(row, col, QTableWidgetItem(value))
        self.ref_table.resizeColumnsToContents()

    # -- settings --------------------------------------------------------
    def refresh(self) -> None:
        """Re-read the layout setting when the page is shown."""
        layout_key = self.db.get_setting("keyboard_layout",
                                         "amharic_phonetic")
        idx = self.layout_combo.findData(layout_key)
        if idx >= 0:
            self.layout_combo.blockSignals(True)
            self.layout_combo.setCurrentIndex(idx)
            self.layout_combo.blockSignals(False)
        self.keyboard.set_layout(layout_key)

    def _layout_picked(self, _index: int) -> None:
        layout_key = self.layout_combo.currentData()
        if not layout_key:
            return
        self.db.set_setting("keyboard_layout", layout_key)
        self.keyboard.set_layout(layout_key)
        if self.on_setting_change:
            self.on_setting_change("keyboard_layout", layout_key)

    # -- keyboard wiring ---------------------------------------------------
    def _insert_keyboard_text(self, text: str) -> None:
        self.test_edit.insertPlainText(text)
        self.committed_label.setText(
            f"Committed: {self.test_edit.toPlainText()[-30:]}"
            if self.test_edit.toPlainText() else "Committed: —")
        self.test_edit.setFocus()

    def _delete_keyboard_char(self) -> None:
        cursor = self.test_edit.textCursor()
        cursor.deletePreviousChar()
        self.test_edit.setTextCursor(cursor)
        self.test_edit.setFocus()

    def _move_cursor(self, direction: str) -> None:
        cursor = self.test_edit.textCursor()
        op = {"Left": QTextCursor.Left, "Right": QTextCursor.Right,
              "Up": QTextCursor.Up, "Down": QTextCursor.Down}[direction]
        cursor.movePosition(op)
        self.test_edit.setTextCursor(cursor)
        self.test_edit.setFocus()

    def _on_pending_changed(self, preview: str, raw: str) -> None:
        if raw:
            self.pending_label.setText(f"Pending: {preview}  ({raw})")
        else:
            self.pending_label.setText("Pending: —")

    def _commit_pending(self) -> None:
        text = self.keyboard.engine.flush()
        if text:
            self._insert_keyboard_text(text)
        self._on_pending_changed("", "")

    def retranslate(self, lang: str) -> None:
        self.lang = lang
        self.title_label.setText(tr(lang, "nav_keyboard"))
        self.hint_label.setText(_REFERENCE_TEXT)
