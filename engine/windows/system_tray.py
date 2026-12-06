"""System tray icon — Phase 4.

A ``QSystemTrayIcon`` with a right-click menu. Every menu item does
its real action (via signals the main window connects); there are no
placeholder entries. Closing the main window hides it to the tray
when the tray is enabled (Settings toggle ``tray_enabled``); the
window is restored by clicking the tray icon or choosing Open.

Note for headless testing: whether a tray icon is actually *visible*
depends on the OS tray (``QSystemTrayIcon.isSystemTrayAvailable()``),
which is False on this offscreen Linux machine. The menu actions
themselves are fully testable headlessly by triggering the actions
and asserting the resulting navigation/state change.
"""

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QAction, QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon


def make_tray_icon() -> QIcon:
    """Draw the tray icon (no icon file needed): a blue square with G."""
    pixmap = QPixmap(32, 32)
    pixmap.fill(QColor("#2f6fed"))
    painter = QPainter(pixmap)
    painter.setPen(QColor("#ffffff"))
    font = QFont()
    font.setBold(True)
    font.setPointSize(20)
    painter.setFont(font)
    painter.drawText(pixmap.rect(), 0x84, "G")  # AlignCenter
    painter.end()
    return QIcon(pixmap)


class GeezFlowTray(QObject):
    """Tray icon + menu. Emits one signal per menu action."""

    open_requested = Signal()
    quick_typing_requested = Signal()
    voice_typing_requested = Signal()
    keyboard_toggle_requested = Signal()
    language_switch_requested = Signal()
    settings_requested = Signal()
    exit_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.tray = QSystemTrayIcon(parent)
        self.tray.setIcon(make_tray_icon())
        self.tray.setToolTip("GeezFlow — Amharic Typing, Made Effortless.")
        self.tray.activated.connect(self._on_activated)

        menu = QMenu()
        self.actions: dict[str, QAction] = {}

        def add(text: str, signal: Signal, key: str) -> QAction:
            action = QAction(text, menu)
            action.triggered.connect(signal.emit)
            menu.addAction(action)
            self.actions[key] = action
            return action

        add("Open GeezFlow", self.open_requested, "open")
        add("Quick Typing", self.quick_typing_requested, "quick_typing")
        add("Voice Typing", self.voice_typing_requested, "voice_typing")
        self.keyboard_action = QAction("Hide On-Screen Keyboard", menu)
        self.keyboard_action.setCheckable(True)
        self.keyboard_action.setChecked(True)
        self.keyboard_action.triggered.connect(
            self.keyboard_toggle_requested.emit)
        menu.addAction(self.keyboard_action)
        self.actions["keyboard"] = self.keyboard_action
        self.language_action = QAction("Switch to English", menu)
        self.language_action.triggered.connect(
            self.language_switch_requested.emit)
        menu.addAction(self.language_action)
        self.actions["language"] = self.language_action
        add("Settings", self.settings_requested, "settings")
        menu.addSeparator()
        add("Exit", self.exit_requested, "exit")

        self.tray.setContextMenu(menu)
        self._menu = menu

    # -- state ----------------------------------------------------------
    @staticmethod
    def is_system_tray_available() -> bool:
        return QSystemTrayIcon.isSystemTrayAvailable()

    @property
    def is_visible(self) -> bool:
        return self.tray.isVisible()

    def show(self) -> None:
        self.tray.show()

    def hide(self) -> None:
        self.tray.hide()

    def set_keyboard_visible(self, visible: bool) -> None:
        """Sync the checkable keyboard action with the real state."""
        self.keyboard_action.blockSignals(True)
        self.keyboard_action.setChecked(visible)
        self.keyboard_action.blockSignals(False)
        self.keyboard_action.setText(
            "Hide On-Screen Keyboard" if visible
            else "Show On-Screen Keyboard")

    def set_language_label(self, current_layout: str) -> None:
        """Label the switch action with the language it switches TO."""
        target = ("English" if current_layout == "amharic_phonetic"
                  else "Amharic")
        self.language_action.setText(f"Switch to {target}")

    # -- events -----------------------------------------------------------
    def _on_activated(self, reason) -> None:
        # Single click (Trigger) or double-click restores the window.
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.open_requested.emit()
