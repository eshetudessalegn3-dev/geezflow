"""On-screen keyboard (Phase 2 shell).

A realistic QWERTY keyboard with every key clickable. Every click goes
through :class:`engine.keyboard.engine.KeyboardEngine` — the widget never
inserts text itself and never bypasses the engine:

    key clicked -> engine.press_key(key) -> engine.commit() -> signal
    insert_text(text) -> the active editor inserts it
    Backspace   -> engine.backspace(); if False, signal delete_requested()
    arrows      -> signal cursor_move_requested(direction)

Two modes:
  * Docked — the widget sits below the editor inside the editor page.
  * Floating — the same widget inside a separate resizable window
    (``FloatingKeyboardWindow``), draggable, with an always-on-top
    toggle, minimize/close buttons, and reopenable from the editor.

Layout selector (English / Amharic phonetic) changes the key labels;
the engine applies the layout. In Phase 3 the engine is real phonetic
composition (see ``engine/keyboard/engine.py``): a syllable stays
pending in the engine while it can still be extended, and the keyboard
shows it in the pending line above the keys until it is final or a
boundary key (Space / Enter / Tab / Escape / arrow keys) flushes it.
"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from engine.keyboard.engine import KeyboardEngine

# Logical key ids, row by row. A tuple is (key_id, display, width_units).
# Width 1 = one key; Space spans 6.
_ROWS = [
    [("`", "`", 1), ("1", "1", 1), ("2", "2", 1), ("3", "3", 1),
     ("4", "4", 1), ("5", "5", 1), ("6", "6", 1), ("7", "7", 1),
     ("8", "8", 1), ("9", "9", 1), ("0", "0", 1), ("-", "-", 1),
     ("=", "=", 1), ("Backspace", "⌫", 2)],
    [("Tab", "Tab", 1.5), ("q", "q", 1), ("w", "w", 1), ("e", "e", 1),
     ("r", "r", 1), ("t", "t", 1), ("y", "y", 1), ("u", "u", 1),
     ("i", "i", 1), ("o", "o", 1), ("p", "p", 1), ("[", "[", 1),
     ("]", "]", 1), ("\\", "\\", 1.5)],
    [("CapsLock", "Caps", 1.8), ("a", "a", 1), ("s", "s", 1), ("d", "d", 1),
     ("f", "f", 1), ("g", "g", 1), ("h", "h", 1), ("j", "j", 1),
     ("k", "k", 1), ("l", "l", 1), (";", ";", 1), ("'", "'", 1),
     ("Enter", "Enter", 2.2)],
    [("Shift", "Shift", 2.2), ("z", "z", 1), ("x", "x", 1), ("c", "c", 1),
     ("v", "v", 1), ("b", "b", 1), ("n", "n", 1), ("m", "m", 1),
     (",", ",", 1), (".", ".", 1), ("/", "/", 1),
     ("Up", "↑", 1), ("Shift", "Shift", 1.2)],
    [("Escape", "Esc", 1), ("Left", "←", 1), ("Space", "Space", 6),
     ("Right", "→", 1), ("Down", "↓", 1)],
]

# Two Shift keys share one logical id; keep both buttons in sync.
KEY_SIZES = {
    "small": (34, 30),
    "medium": (44, 40),
    "large": (56, 52),
}


class OnScreenKeyboard(QWidget):
    """Clickable QWERTY keyboard that drives a KeyboardEngine.

    Signals (the editor connects to these):
      insert_text(str)            — text the editor must insert at the cursor
      delete_requested()          — delete one char before the cursor
      cursor_move_requested(str)  — "Left"/"Right"/"Up"/"Down"
      escape_pressed()            — Escape was clicked
    """

    insert_text = Signal(str)
    delete_requested = Signal()
    cursor_move_requested = Signal(str)
    escape_pressed = Signal()
    # Emitted whenever the pending (uncommitted) syllable changes:
    # (fidel preview, raw keystrokes), both "" when nothing is pending.
    pending_changed = Signal(str, str)

    def __init__(self, layout: str = "amharic_phonetic",
                 size: str = "medium", parent=None):
        super().__init__(parent)
        self.engine = KeyboardEngine(layout)
        self._size = size if size in KEY_SIZES else "medium"
        self.key_buttons: dict[str, list[QPushButton]] = {}
        self._build_ui()
        self._apply_size()
        self._refresh_labels()
        self._refresh_pending()

    # -- construction ---------------------------------------------------
    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(4)
        # Pending-input preview (Phase 3): while a syllable is being
        # composed it lives in the engine, not in the editor yet. This
        # line shows it so the user can see e.g. "li" -> "ሊ" live.
        self.pending_label = QLabel()
        self.pending_label.setObjectName("muted")
        layout.addWidget(self.pending_label)
        for row in _ROWS:
            row_layout = QHBoxLayout()
            row_layout.setSpacing(4)
            for key_id, display, width in row:
                btn = QPushButton(display)
                btn.setObjectName("keyButton")
                btn.setFocusPolicy(Qt.NoFocus)  # keep focus in the editor
                btn.clicked.connect(
                    lambda _c=False, k=key_id: self._on_key_clicked(k))
                self.key_buttons.setdefault(key_id, []).append(btn)
                row_layout.addWidget(btn, int(width * 10))
            row_layout.addStretch(0)
            layout.addLayout(row_layout)

    # -- public API ------------------------------------------------------
    def set_layout(self, layout: str) -> None:
        self.engine.set_layout(layout)
        self._refresh_labels()
        self._refresh_pending()

    def set_key_size(self, size: str) -> None:
        if size in KEY_SIZES:
            self._size = size
            self._apply_size()

    @property
    def key_size(self) -> str:
        return self._size

    def press_key(self, key_id: str) -> None:
        """Drive one key through the engine (also used by tests)."""
        self._on_key_clicked(key_id)

    # -- internals --------------------------------------------------------
    def _apply_size(self) -> None:
        width, height = KEY_SIZES[self._size]
        for buttons in self.key_buttons.values():
            for btn in buttons:
                btn.setMinimumHeight(height)
                btn.setMinimumWidth(width)

    def _refresh_labels(self) -> None:
        for key_id, buttons in self.key_buttons.items():
            if key_id in ("Backspace", "Tab", "CapsLock", "Enter",
                          "Shift", "Escape", "Space", "Left", "Right",
                          "Up", "Down"):
                continue
            label = self.engine.display_label(key_id)
            for btn in buttons:
                btn.setText(label)
        self._refresh_modifier_styles()

    def _refresh_modifier_styles(self) -> None:
        for key_id, active in (("Shift", self.engine.shift_active),
                               ("CapsLock", self.engine.caps_active)):
            for btn in self.key_buttons.get(key_id, []):
                btn.setStyleSheet(
                    "background-color: #2f6fed; color: #ffffff;"
                    if active else "")

    def _refresh_pending(self) -> None:
        """Show the engine's pending syllable (or clear the line)."""
        raw = self.engine.pending_raw
        if raw:
            text = f"Pending: {self.engine.pending_text}  ({raw})"
        else:
            text = ""
        self.pending_label.setText(text)
        self.pending_changed.emit(self.engine.pending_text, raw)

    def _on_key_clicked(self, key_id: str) -> None:
        if key_id == "Backspace":
            if not self.engine.backspace():
                self.delete_requested.emit()
            self._refresh_pending()
            return
        if key_id in ("Left", "Right", "Up", "Down"):
            # Cursor moves are commit boundaries: flush any pending
            # syllable into the editor first, then move the cursor.
            text = self.engine.flush()
            if text:
                self.insert_text.emit(text)
            self._refresh_pending()
            self.cursor_move_requested.emit(key_id)
            return
        if key_id == "Escape":
            text = self.engine.flush()
            if text:
                self.insert_text.emit(text)
            self._refresh_pending()
            self.escape_pressed.emit()
            return
        self.engine.press_key(key_id)
        text = self.engine.commit()
        if text:
            self.insert_text.emit(text)
        self._refresh_pending()
        if key_id in ("Shift", "CapsLock"):
            self._refresh_labels()
        else:
            self._refresh_modifier_styles()


class FloatingKeyboardWindow(QWidget):
    """Floating, resizable keyboard window.

    Draggable by its title bar (standard window behaviour), with an
    always-on-top toggle, minimize and close buttons. Closing hides the
    window instead of destroying it, so the editor can reopen it.
    """

    def __init__(self, layout: str = "amharic_phonetic",
                 size: str = "medium", parent=None):
        super().__init__(parent)
        self.setWindowTitle("GeezFlow Keyboard")
        self.setWindowFlags(Qt.Window | Qt.WindowMinimizeButtonHint
                            | Qt.WindowCloseButtonHint)
        self.resize(720, 280)
        self.setMinimumSize(520, 200)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(4, 4, 4, 4)
        bar = QHBoxLayout()
        self.on_top_check = QCheckBox("Always on top")
        self.on_top_check.toggled.connect(self._toggle_on_top)
        bar.addWidget(self.on_top_check)
        bar.addStretch(1)
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.close)
        bar.addWidget(close_btn)
        outer.addLayout(bar)

        self.keyboard = OnScreenKeyboard(layout=layout, size=size)
        outer.addWidget(self.keyboard)

    def _toggle_on_top(self, checked: bool) -> None:
        flags = self.windowFlags()
        if checked:
            self.setWindowFlags(flags | Qt.WindowStaysOnTopHint)
        else:
            self.setWindowFlags(flags & ~Qt.WindowStaysOnTopHint)
        self.show()  # window flags only take effect after re-showing

    def closeEvent(self, event):  # noqa: N802 - Qt naming
        event.ignore()
        self.hide()

    # Convenience pass-throughs so callers treat this like the keyboard.
    def set_layout(self, layout: str) -> None:
        self.keyboard.set_layout(layout)

    def set_key_size(self, size: str) -> None:
        self.keyboard.set_key_size(size)
