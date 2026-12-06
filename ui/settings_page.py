"""Settings page — reads and writes the SQLite settings table.

Changes apply immediately: theme and language update the whole
application at once, and every change is written to the database so it
survives a restart. Phase 2 adds the remaining general sections:
autosave interval, notifications, interface font size, keyboard layout,
on-screen keyboard visibility default, and keyboard size.
"""

from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from app._version import __version__
from database.database import Database
from engine.windows import startup as windows_startup
from engine.windows.shortcut_manager import (
    DEFAULT_LANGUAGE_HOTKEY, canonical_shortcut)
from ui.i18n import LAYOUT_NAMES, SUPPORTED_LANGUAGES, tr

WORKSPACE_CHOICES = [
    "home", "quick_typing", "voice_typing", "transcription",
    "script_writer", "documents", "dictionary", "keyboard",
    "ai_models", "history",
]

KEYBOARD_SIZE_CHOICES = ["small", "medium", "large"]


def apply_interface_font_size(size: int) -> None:
    """Apply the interface font size application-wide."""
    app = QApplication.instance()
    if app is not None:
        font = app.font()
        font.setPointSize(int(size))
        app.setFont(font)


class SettingsPage(QWidget):
    def __init__(self, db: Database, lang: str = "en",
                 on_theme_change=None, on_language_change=None,
                 on_setting_change=None, parent=None):
        super().__init__(parent)
        self.db = db
        self.lang = lang
        self.on_theme_change = on_theme_change
        self.on_language_change = on_language_change
        self.on_setting_change = on_setting_change

        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 28, 28, 28)
        layout.setSpacing(16)

        self.title_label = QLabel()
        self.title_label.setObjectName("heading")
        layout.addWidget(self.title_label)

        form = QFormLayout()
        form.setSpacing(14)

        self.theme_label = QLabel()
        self.theme_combo = QComboBox()
        self.theme_combo.addItem("", "dark")
        self.theme_combo.addItem("", "light")
        self.theme_combo.currentIndexChanged.connect(self._theme_picked)
        form.addRow(self.theme_label, self.theme_combo)

        self.lang_label = QLabel()
        self.lang_combo = QComboBox()
        for code, name in SUPPORTED_LANGUAGES:
            self.lang_combo.addItem(name, code)
        self.lang_combo.currentIndexChanged.connect(self._lang_picked)
        form.addRow(self.lang_label, self.lang_combo)

        self.autosave_label = QLabel()
        self.autosave_check = QCheckBox()
        self.autosave_check.toggled.connect(self._autosave_toggled)
        form.addRow(self.autosave_label, self.autosave_check)

        self.autosave_interval_label = QLabel()
        self.autosave_interval_spin = QSpinBox()
        self.autosave_interval_spin.setRange(5, 300)
        self.autosave_interval_spin.setSuffix(" s")
        self.autosave_interval_spin.valueChanged.connect(
            self._autosave_interval_changed)
        form.addRow(self.autosave_interval_label, self.autosave_interval_spin)

        self.notifications_label = QLabel()
        self.notifications_check = QCheckBox()
        self.notifications_check.toggled.connect(self._notifications_toggled)
        form.addRow(self.notifications_label, self.notifications_check)

        # Phase 7: autocorrect from the user's own dictionary
        # correction rules — opt-in, default OFF. When off, nothing
        # is ever changed automatically.
        self.autocorrect_label = QLabel()
        self.autocorrect_check = QCheckBox()
        self.autocorrect_check.toggled.connect(self._autocorrect_toggled)
        form.addRow(self.autocorrect_label, self.autocorrect_check)

        # Phase 8: Low-memory mode — opt-in, default OFF. What it
        # does (and does not do) is spelled out in the hint and in
        # docs/phase8.md; the setting itself only flips the flag.
        self.low_memory_label = QLabel()
        self.low_memory_check = QCheckBox()
        self.low_memory_check.toggled.connect(self._low_memory_toggled)
        form.addRow(self.low_memory_label, self.low_memory_check)
        self.low_memory_hint = QLabel()
        self.low_memory_hint.setObjectName("muted")
        self.low_memory_hint.setWordWrap(True)
        form.addRow(QLabel(), self.low_memory_hint)

        self.font_size_label = QLabel()
        self.font_size_spin = QSpinBox()
        self.font_size_spin.setRange(10, 18)
        self.font_size_spin.valueChanged.connect(self._font_size_changed)
        form.addRow(self.font_size_label, self.font_size_spin)

        self.workspace_label = QLabel()
        self.workspace_combo = QComboBox()
        for page_id in WORKSPACE_CHOICES:
            self.workspace_combo.addItem("", page_id)
        self.workspace_combo.currentIndexChanged.connect(self._workspace_picked)
        form.addRow(self.workspace_label, self.workspace_combo)

        self.layout_label = QLabel()
        self.layout_combo = QComboBox()
        for key in ("amharic_phonetic", "english"):
            self.layout_combo.addItem("", key)
        self.layout_combo.currentIndexChanged.connect(self._layout_picked)
        form.addRow(self.layout_label, self.layout_combo)

        self.keyboard_visible_label = QLabel()
        self.keyboard_visible_check = QCheckBox()
        self.keyboard_visible_check.toggled.connect(
            self._keyboard_visible_toggled)
        form.addRow(self.keyboard_visible_label, self.keyboard_visible_check)

        self.keyboard_size_label = QLabel()
        self.keyboard_size_combo = QComboBox()
        for size in KEYBOARD_SIZE_CHOICES:
            self.keyboard_size_combo.addItem("", size)
        self.keyboard_size_combo.currentIndexChanged.connect(
            self._keyboard_size_picked)
        form.addRow(self.keyboard_size_label, self.keyboard_size_combo)

        # Phase 4: Windows integration (tray, startup, global hotkey).
        self.tray_label = QLabel()
        self.tray_check = QCheckBox()
        self.tray_check.toggled.connect(self._tray_toggled)
        form.addRow(self.tray_label, self.tray_check)

        self.startup_label = QLabel()
        self.startup_check = QCheckBox()
        self.startup_check.setEnabled(windows_startup.available)
        self.startup_check.toggled.connect(self._startup_toggled)
        form.addRow(self.startup_label, self.startup_check)

        self.hotkey_label = QLabel()
        self.hotkey_edit = QLineEdit()
        self.hotkey_edit.setPlaceholderText(DEFAULT_LANGUAGE_HOTKEY)
        self.hotkey_edit.editingFinished.connect(self._hotkey_changed)
        form.addRow(self.hotkey_label, self.hotkey_edit)
        self.hotkey_hint = QLabel()
        self.hotkey_hint.setObjectName("muted")
        form.addRow(QLabel(), self.hotkey_hint)

        layout.addLayout(form)

        self.saved_label = QLabel()
        self.saved_label.setObjectName("muted")
        layout.addWidget(self.saved_label)

        # Phase 9: version display — reads the single source of
        # truth (app/_version.py), never a hard-coded string.
        self.version_label = QLabel(f"GeezFlow {__version__}")
        self.version_label.setObjectName("muted")
        layout.addWidget(self.version_label)

        layout.addStretch(1)
        self._load_from_db()
        self.retranslate(lang)

    # -- load ----------------------------------------------------------
    def _load_from_db(self) -> None:
        theme = self.db.get_setting("theme", "dark")
        idx = self.theme_combo.findData(theme)
        if idx >= 0:
            self.theme_combo.blockSignals(True)
            self.theme_combo.setCurrentIndex(idx)
            self.theme_combo.blockSignals(False)
        lang = self.db.get_setting("language", "en")
        idx = self.lang_combo.findData(lang)
        if idx >= 0:
            self.lang_combo.blockSignals(True)
            self.lang_combo.setCurrentIndex(idx)
            self.lang_combo.blockSignals(False)
        self.autosave_check.blockSignals(True)
        self.autosave_check.setChecked(
            self.db.get_setting("autosave", "true") == "true")
        self.autosave_check.blockSignals(False)
        self.autosave_interval_spin.blockSignals(True)
        try:
            interval = int(self.db.get_setting("autosave_interval", "30"))
        except ValueError:
            interval = 30
        self.autosave_interval_spin.setValue(interval)
        self.autosave_interval_spin.blockSignals(False)
        self.notifications_check.blockSignals(True)
        self.notifications_check.setChecked(
            self.db.get_setting("notifications", "true") == "true")
        self.notifications_check.blockSignals(False)
        self.autocorrect_check.blockSignals(True)
        self.autocorrect_check.setChecked(
            self.db.get_setting("autocorrect", "false") == "true")
        self.autocorrect_check.blockSignals(False)
        self.low_memory_check.blockSignals(True)
        self.low_memory_check.setChecked(
            self.db.get_setting("low_memory_mode", "false") == "true")
        self.low_memory_check.blockSignals(False)
        self.font_size_spin.blockSignals(True)
        try:
            font_size = int(self.db.get_setting("interface_font_size", "13"))
        except ValueError:
            font_size = 13
        self.font_size_spin.setValue(font_size)
        self.font_size_spin.blockSignals(False)
        ws = self.db.get_setting("default_workspace", "home")
        idx = self.workspace_combo.findData(ws)
        if idx >= 0:
            self.workspace_combo.blockSignals(True)
            self.workspace_combo.setCurrentIndex(idx)
            self.workspace_combo.blockSignals(False)
        layout_key = self.db.get_setting("keyboard_layout", "amharic_phonetic")
        idx = self.layout_combo.findData(layout_key)
        if idx >= 0:
            self.layout_combo.blockSignals(True)
            self.layout_combo.setCurrentIndex(idx)
            self.layout_combo.blockSignals(False)
        self.keyboard_visible_check.blockSignals(True)
        self.keyboard_visible_check.setChecked(
            self.db.get_setting("keyboard_visible", "true") == "true")
        self.keyboard_visible_check.blockSignals(False)
        size = self.db.get_setting("keyboard_size", "medium")
        idx = self.keyboard_size_combo.findData(size)
        if idx >= 0:
            self.keyboard_size_combo.blockSignals(True)
            self.keyboard_size_combo.setCurrentIndex(idx)
            self.keyboard_size_combo.blockSignals(False)
        self.tray_check.blockSignals(True)
        self.tray_check.setChecked(
            self.db.get_setting("tray_enabled", "true") == "true")
        self.tray_check.blockSignals(False)
        self.startup_check.blockSignals(True)
        self.startup_check.setChecked(
            self.db.get_setting("startup_enabled", "false") == "true")
        self.startup_check.blockSignals(False)
        self.hotkey_edit.blockSignals(True)
        self.hotkey_edit.setText(self.db.get_setting(
            "language_switch_hotkey", DEFAULT_LANGUAGE_HOTKEY))
        self.hotkey_edit.blockSignals(False)

    def refresh(self) -> None:
        self._load_from_db()

    # -- change handlers (write through to the database) ---------------
    def _save(self, key: str, value: str) -> None:
        self.db.set_setting(key, value)
        self.db.log_activity("Setting changed", f"{key}={value}")
        self._show_saved()
        if self.on_setting_change:
            self.on_setting_change(key, value)

    def _theme_picked(self, index: int) -> None:
        theme = self.theme_combo.itemData(index)
        if theme:
            self._save("theme", theme)
            if self.on_theme_change:
                self.on_theme_change(theme)

    def _lang_picked(self, index: int) -> None:
        code = self.lang_combo.itemData(index)
        if code:
            self._save("language", code)
            if self.on_language_change:
                self.on_language_change(code)

    def _autosave_toggled(self, checked: bool) -> None:
        self._save("autosave", "true" if checked else "false")

    def _autosave_interval_changed(self, value: int) -> None:
        self._save("autosave_interval", str(value))

    def _notifications_toggled(self, checked: bool) -> None:
        self._save("notifications", "true" if checked else "false")

    def _autocorrect_toggled(self, checked: bool) -> None:
        self._save("autocorrect", "true" if checked else "false")

    def _low_memory_toggled(self, checked: bool) -> None:
        self._save("low_memory_mode", "true" if checked else "false")

    def _font_size_changed(self, value: int) -> None:
        self._save("interface_font_size", str(value))
        apply_interface_font_size(value)

    def _workspace_picked(self, index: int) -> None:
        ws = self.workspace_combo.itemData(index)
        if ws:
            self._save("default_workspace", ws)

    def _layout_picked(self, index: int) -> None:
        layout_key = self.layout_combo.itemData(index)
        if layout_key:
            self._save("keyboard_layout", layout_key)

    def _keyboard_visible_toggled(self, checked: bool) -> None:
        self._save("keyboard_visible", "true" if checked else "false")

    def _keyboard_size_picked(self, index: int) -> None:
        size = self.keyboard_size_combo.itemData(index)
        if size:
            self._save("keyboard_size", size)

    def _tray_toggled(self, checked: bool) -> None:
        self._save("tray_enabled", "true" if checked else "false")

    def _startup_toggled(self, checked: bool) -> None:
        self._save("startup_enabled", "true" if checked else "false")

    def _hotkey_changed(self) -> None:
        """Validate the hotkey text; save the canonical form or revert."""
        text = self.hotkey_edit.text().strip()
        if not text:
            text = DEFAULT_LANGUAGE_HOTKEY
        try:
            canonical = canonical_shortcut(text)
        except ValueError:
            self.saved_label.setText(tr(self.lang, "settings_hotkey_invalid"))
            self.hotkey_edit.blockSignals(True)
            self.hotkey_edit.setText(self.db.get_setting(
                "language_switch_hotkey", DEFAULT_LANGUAGE_HOTKEY))
            self.hotkey_edit.blockSignals(False)
            return
        self.hotkey_edit.blockSignals(True)
        self.hotkey_edit.setText(canonical)
        self.hotkey_edit.blockSignals(False)
        self._save("language_switch_hotkey", canonical)

    def _show_saved(self) -> None:
        self.saved_label.setText(tr(self.lang, "settings_saved"))

    def retranslate(self, lang: str) -> None:
        self.lang = lang
        self.title_label.setText(tr(lang, "settings_title"))
        self.theme_label.setText(tr(lang, "settings_theme"))
        self.lang_label.setText(tr(lang, "settings_language_default"))
        self.autosave_label.setText(tr(lang, "settings_autosave"))
        self.autosave_interval_label.setText(
            tr(lang, "settings_autosave_interval"))
        self.notifications_label.setText(tr(lang, "settings_notifications"))
        self.autocorrect_label.setText(tr(lang, "settings_autocorrect"))
        self.low_memory_label.setText(tr(lang, "settings_low_memory"))
        self.low_memory_hint.setText(tr(lang, "settings_low_memory_hint"))
        self.font_size_label.setText(tr(lang, "settings_interface_font_size"))
        self.workspace_label.setText(tr(lang, "settings_default_workspace"))
        self.layout_label.setText(tr(lang, "settings_keyboard_layout"))
        self.keyboard_visible_label.setText(
            tr(lang, "settings_keyboard_visible"))
        self.keyboard_size_label.setText(tr(lang, "settings_keyboard_size"))
        self.tray_label.setText(tr(lang, "settings_tray"))
        if windows_startup.available:
            self.startup_label.setText(tr(lang, "settings_startup"))
        else:
            self.startup_label.setText(
                tr(lang, "settings_startup_unavailable"))
        self.hotkey_label.setText(tr(lang, "settings_language_hotkey"))
        self.hotkey_hint.setText(tr(lang, "settings_hotkey_hint"))
        self.theme_combo.setItemText(0, tr(lang, "settings_theme_dark"))
        self.theme_combo.setItemText(1, tr(lang, "settings_theme_light"))
        for i, page_id in enumerate(WORKSPACE_CHOICES):
            self.workspace_combo.setItemText(i, tr(lang, f"nav_{page_id}"))
        for i, key in enumerate(("amharic_phonetic", "english")):
            names = LAYOUT_NAMES[key]
            self.layout_combo.setItemText(i, names.get(lang, names["en"]))
        for i, size in enumerate(KEYBOARD_SIZE_CHOICES):
            self.keyboard_size_combo.setItemText(
                i, tr(lang, f"settings_keyboard_size_{size}"))
