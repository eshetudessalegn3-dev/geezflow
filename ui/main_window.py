"""GeezFlow main window: sidebar, top bar, stacked pages, status bar.

All navigation is real: every sidebar item switches to a real page.
Pages built in later phases show an honest placeholder naming the phase
that builds them.
"""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QStackedWidget,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

from app._version import __version__
from app.configuration import DEFAULT_SETTINGS, PAGE_IDS
from app.paths import resource_path
from database.database import Database
from ui.dashboard import DashboardPage
from ui.dictionary import DictionaryPage
from ui.documents_page import DocumentsPage
from ui.editor_page import EditorPage
from ui.history_page import HistoryPage
from ui.i18n import LAYOUT_NAMES, SUPPORTED_LANGUAGES, tr
from ui.keyboard_page import KeyboardPage
from ui.model_manager import ModelManagerPage
from ui.placeholder import PLACEHOLDER_INFO, PlaceholderPage
from ui.script_writer import ScriptWriterPage
from ui.settings_page import SettingsPage, apply_interface_font_size
from ui.transcription import TranscriptionPage
from ui.voice_typing import VoiceTypingPage

THEMES_DIR = resource_path("ui", "themes")


class MainWindow(QMainWindow):
    def __init__(self, db: Database, parent=None):
        super().__init__(parent)
        self.db = db
        self.lang = db.get_setting("language", DEFAULT_SETTINGS["language"])
        self.setWindowTitle(f"GeezFlow {__version__} — Amharic Typing, Made Effortless.")
        self.resize(1100, 700)
        self.setMinimumSize(900, 560)

        self._build_ui()
        # Push the editor's initial 0/0/0 counts now the status bar exists.
        self.pages["quick_typing"].update_counts()
        self._load_state()
        self._apply_language(self.lang)
        self._setup_windows_integration()

        # Open the workspace the user chose as default.
        start = db.get_setting("default_workspace", "home")
        if start not in PAGE_IDS:
            start = "home"
        self.navigate(start)

    # -- construction ---------------------------------------------------
    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Top bar
        topbar = QWidget()
        topbar.setObjectName("topbar")
        top = QHBoxLayout(topbar)
        top.setContentsMargins(14, 8, 14, 8)
        top.setSpacing(14)

        logo = QLabel("GeezFlow")
        logo.setStyleSheet("font-size: 18px; font-weight: 700;")
        top.addWidget(logo)
        self.tagline_label = QLabel()
        self.tagline_label.setObjectName("muted")
        top.addWidget(self.tagline_label)
        top.addSpacing(8)
        self.workspace_label = QLabel()
        self.workspace_label.setStyleSheet("font-size: 14px; font-weight: 600;")
        top.addWidget(self.workspace_label)
        top.addStretch(1)

        self.keyboard_status = QLabel()
        self.keyboard_status.setObjectName("muted")
        top.addWidget(self.keyboard_status)
        self.ai_status = QLabel()
        self.ai_status.setObjectName("muted")
        top.addWidget(self.ai_status)

        self.lang_combo = QComboBox()
        for code, name in SUPPORTED_LANGUAGES:
            self.lang_combo.addItem(name, code)
        self.lang_combo.setToolTip("Language / ቋንቋ")
        self.lang_combo.currentIndexChanged.connect(self._language_picked)
        top.addWidget(self.lang_combo)

        self.theme_combo = QComboBox()
        self.theme_combo.addItem("", "dark")
        self.theme_combo.addItem("", "light")
        self.theme_combo.setToolTip("Theme")
        self.theme_combo.currentIndexChanged.connect(self._theme_picked)
        top.addWidget(self.theme_combo)

        settings_btn = QPushButton("⚙")
        settings_btn.setToolTip("Settings")
        settings_btn.setFixedWidth(36)
        settings_btn.clicked.connect(lambda: self.navigate("settings"))
        top.addWidget(settings_btn)

        root.addWidget(topbar)

        # Body: sidebar + pages
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        sidebar = QWidget()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(200)
        self.sidebar_widget = sidebar
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(10, 14, 10, 14)
        side.setSpacing(4)

        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        self.nav_buttons: dict[str, QPushButton] = {}
        for page_id in PAGE_IDS:
            btn = QPushButton()
            btn.setObjectName("navButton")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(
                lambda _checked=False, p=page_id: self.navigate(p))
            self.nav_group.addButton(btn)
            self.nav_buttons[page_id] = btn
            side.addWidget(btn)
        side.addStretch(1)
        body.addWidget(sidebar)

        self.stack = QStackedWidget()
        self.pages: dict[str, QWidget] = {}
        # Pages are added in PAGE_IDS order: navigate() indexes by it.
        self.pages["home"] = DashboardPage(
            self.db, self.lang,
            on_navigate=self.navigate,
            on_theme_change=self.apply_theme,
            on_setting_change=self._setting_changed,
            on_open_document=self.open_document_in_editor,
        )
        self.pages["quick_typing"] = EditorPage(
            self.db, self.lang, on_focus_mode=self.set_focus_mode)
        self.pages["quick_typing"].counts_changed.connect(
            self._on_editor_counts)
        self.pages["quick_typing"].autosaved.connect(
            lambda _t: self._refresh_status_bar())
        self.pages["quick_typing"].keyboard_visibility_changed.connect(
            self._on_editor_keyboard_visibility)
        self.pages["quick_typing"].open_requested.connect(
            lambda: self.navigate("documents"))
        for page_id in PLACEHOLDER_INFO:
            self.pages[page_id] = PlaceholderPage(page_id, self.lang)
        self.pages["script_writer"] = ScriptWriterPage(
            self.db, self.lang, on_focus_mode=self.set_focus_mode,
            on_open_voice=self._open_voice_for_script)
        self.pages["dictionary"] = DictionaryPage(self.db, self.lang)
        self.pages["voice_typing"] = VoiceTypingPage(
            self.db, self.lang,
            on_insert_text=self.insert_voice_text,
            on_open_models=lambda: self.navigate("ai_models"))
        self.pages["transcription"] = TranscriptionPage(
            self.db, self.lang,
            on_insert_text=self.insert_voice_text,
            on_open_models=lambda: self.navigate("ai_models"))
        self.pages["ai_models"] = ModelManagerPage(
            self.db, self.lang, on_setting_change=self._setting_changed)
        self.pages["keyboard"] = KeyboardPage(
            self.db, self.lang, on_setting_change=self._setting_changed)
        self.pages["documents"] = DocumentsPage(
            self.db, self.lang,
            on_open_document=self.open_document_in_editor,
            on_new_document=self.new_document_in_editor,
        )
        self.pages["history"] = HistoryPage(self.db, self.lang)
        self.pages["settings"] = SettingsPage(
            self.db, self.lang,
            on_theme_change=self.apply_theme,
            on_language_change=self.set_language,
            on_setting_change=self._setting_changed,
        )
        for page_id in PAGE_IDS:
            self.stack.addWidget(self.pages[page_id])
        body.addWidget(self.stack, 1)

        body_widget = QWidget()
        body_widget.setLayout(body)
        root.addWidget(body_widget, 1)

        # Status bar
        status = QStatusBar()
        status.setObjectName("statusbar")
        self.setStatusBar(status)
        self.status_lang = QLabel()
        self.status_keyboard = QLabel()
        self.status_words = QLabel()
        self.status_chars = QLabel()
        self.status_paras = QLabel()
        self.status_autosave = QLabel()
        self.status_model = QLabel()
        for w in (self.status_lang, self.status_keyboard, self.status_words,
                  self.status_chars, self.status_paras, self.status_autosave,
                  self.status_model):
            status.addPermanentWidget(w)
            w.setContentsMargins(8, 0, 8, 0)

    # -- state ----------------------------------------------------------
    def _load_state(self) -> None:
        theme = self.db.get_setting("theme", DEFAULT_SETTINGS["theme"])
        self.apply_theme(theme, persist=False)
        try:
            font_size = int(self.db.get_setting(
                "interface_font_size",
                DEFAULT_SETTINGS["interface_font_size"]))
        except ValueError:
            font_size = 13
        apply_interface_font_size(font_size)
        idx = self.theme_combo.findData(theme)
        if idx >= 0:
            self.theme_combo.blockSignals(True)
            self.theme_combo.setCurrentIndex(idx)
            self.theme_combo.blockSignals(False)
        idx = self.lang_combo.findData(self.lang)
        if idx >= 0:
            self.lang_combo.blockSignals(True)
            self.lang_combo.setCurrentIndex(idx)
            self.lang_combo.blockSignals(False)

    def _setting_changed(self, key: str, value: str) -> None:
        self.db.set_setting(key, value)
        if key == "keyboard_layout":
            editor = self.pages.get("quick_typing")
            if editor is not None:
                editor.set_input_language(value)
            kb_page = self.pages.get("keyboard")
            if kb_page is not None:
                kb_page.refresh()
            if hasattr(self, "tray"):
                self.tray.set_language_label(value)
        elif key == "keyboard_size":
            editor = self.pages.get("quick_typing")
            if editor is not None:
                editor.keyboard.set_key_size(value)
        elif key == "keyboard_visible":
            editor = self.pages.get("quick_typing")
            if editor is not None:
                editor.keyboard.setVisible(value == "true")
                editor.keyboard_toggle.blockSignals(True)
                editor.keyboard_toggle.setChecked(value == "true")
                editor.keyboard_toggle.blockSignals(False)
            if hasattr(self, "tray"):
                self.tray.set_keyboard_visible(value == "true")
        elif key == "interface_font_size":
            try:
                apply_interface_font_size(int(value))
            except ValueError:
                pass
        elif key == "tray_enabled":
            if hasattr(self, "tray"):
                self.tray.show() if value == "true" else self.tray.hide()
        elif key == "startup_enabled":
            from engine.windows import startup
            startup.set_enabled(value == "true")
        elif key == "language_switch_hotkey":
            if hasattr(self, "shortcut_manager"):
                self._register_language_hotkey()
        elif key == "low_memory_mode":
            # Phase 8: apply the mode live — the editor re-reads its
            # debounce/autosave floor, the transcription page evicts
            # any cached ASR engine immediately.
            editor = self.pages.get("quick_typing")
            if editor is not None:
                editor.refresh()
            script = self.pages.get("script_writer")
            if script is not None:
                script.refresh()
            trans = self.pages.get("transcription")
            if trans is not None:
                trans.refresh()
        self._refresh_status_bar()

    # -- Windows integration (Phase 4) --------------------------------------
    def _setup_windows_integration(self) -> None:
        """System tray, global hotkey, close-to-tray.

        All three are platform-guarded inside their modules: on
        non-Windows the tray still builds (its actions are testable)
        but no tray is shown by the OS, and the hotkey manager
        reports unavailable and registers nothing.
        """
        from engine.windows.shortcut_manager import (
            DEFAULT_LANGUAGE_HOTKEY, ShortcutManager)
        from engine.windows.system_tray import GeezFlowTray

        self.tray = GeezFlowTray(self)
        self.tray.open_requested.connect(self._tray_restore)
        self.tray.quick_typing_requested.connect(
            lambda: self._tray_navigate("quick_typing"))
        self.tray.voice_typing_requested.connect(
            lambda: self._tray_navigate("voice_typing"))
        self.tray.keyboard_toggle_requested.connect(
            self._tray_toggle_keyboard)
        self.tray.language_switch_requested.connect(
            self.toggle_input_language)
        self.tray.settings_requested.connect(
            lambda: self._tray_navigate("settings"))
        self.tray.exit_requested.connect(
            lambda: QApplication.instance().quit())
        layout = self.db.get_setting(
            "keyboard_layout", DEFAULT_SETTINGS["keyboard_layout"])
        self.tray.set_language_label(layout)
        self.tray.set_keyboard_visible(
            self.db.get_setting("keyboard_visible", "true") == "true")
        if self.db.get_setting("tray_enabled", "true") == "true":
            self.tray.show()

        self.shortcut_manager = ShortcutManager()
        if self.shortcut_manager.available:
            app = QApplication.instance()
            if app is not None:
                app.installNativeEventFilter(self.shortcut_manager)
        self._register_language_hotkey()

    def _tray_restore(self) -> None:
        """Show and raise the main window (tray icon click / Open)."""
        self.show()
        self.raise_()
        self.activateWindow()

    def _tray_navigate(self, page_id: str) -> None:
        self._tray_restore()
        self.navigate(page_id)

    def _tray_toggle_keyboard(self) -> None:
        editor = self.pages["quick_typing"]
        editor.keyboard_toggle.setChecked(
            not editor.keyboard.isVisible())

    def _on_editor_keyboard_visibility(self, visible: bool) -> None:
        if hasattr(self, "tray"):
            self.tray.set_keyboard_visible(visible)

    def _register_language_hotkey(self) -> None:
        """(Re-)register the global language-switch hotkey from settings."""
        from engine.windows.shortcut_manager import DEFAULT_LANGUAGE_HOTKEY
        self.shortcut_manager.unregister_all()
        spec = self.db.get_setting(
            "language_switch_hotkey", DEFAULT_LANGUAGE_HOTKEY)
        try:
            self.shortcut_manager.register(spec, self.toggle_input_language)
        except (ValueError, RuntimeError):
            # Invalid or already taken: typing stays manual; Settings
            # validates the text when the user edits it.
            pass

    def set_input_language(self, layout: str) -> None:
        """Switch the shared input language (editor, on-screen keyboard,
        keyboard page, tray menu, status bar) and persist it."""
        if layout not in ("english", "amharic_phonetic"):
            return
        self._setting_changed("keyboard_layout", layout)

    def toggle_input_language(self) -> None:
        """Flip English <-> Amharic phonetic (tray menu + hotkey)."""
        current = self.db.get_setting(
            "keyboard_layout", DEFAULT_SETTINGS["keyboard_layout"])
        self.set_input_language(
            "english" if current == "amharic_phonetic"
            else "amharic_phonetic")

    def _should_hide_to_tray(self) -> bool:
        tray = getattr(self, "tray", None)
        return (self.db.get_setting("tray_enabled", "true") == "true"
                and tray is not None and tray.is_visible)

    def closeEvent(self, event):  # noqa: N802 - Qt naming
        if self._should_hide_to_tray():
            event.ignore()
            self.hide()
        else:
            super().closeEvent(event)

    # -- documents / editor ----------------------------------------------
    def open_document_in_editor(self, doc_id: int) -> bool:
        """Open a document in the Quick Typing editor (from dashboard or
        document manager). Returns False if the document does not exist
        or the editor refused (unsaved changes kept by the user)."""
        editor = self.pages["quick_typing"]
        self.navigate("quick_typing")
        return editor.open_document(doc_id)

    def new_document_in_editor(self) -> bool:
        editor = self.pages["quick_typing"]
        self.navigate("quick_typing")
        return editor.new_document()

    def insert_voice_text(self, text: str) -> None:
        """Insert voice-typed text into the editor at the cursor.

        Normally the Quick Typing editor; when the Script Writer
        asked for voice typing (its 🎤 button), the result goes into
        the script instead — the target is used once, then reset.
        """
        target = getattr(self, "_voice_insert_target", None)
        if target is not None:
            self._voice_insert_target = None
            self.navigate("script_writer")
            target(text)
            return
        editor = self.pages["quick_typing"]
        self.navigate("quick_typing")
        editor.insert_text_at_cursor(text)

    def _open_voice_for_script(self) -> None:
        """Script Writer's voice button: open Voice Typing and route
        its Insert result back into the script."""
        script_page = self.pages["script_writer"]
        self._voice_insert_target = script_page.insert_text_at_cursor
        self.navigate("voice_typing")

    def set_focus_mode(self, enabled: bool) -> None:
        """Focus mode hides the sidebar so only the editor is visible."""
        self.sidebar_widget.setVisible(not enabled)

    def _on_editor_counts(self, words: int, chars: int, paras: int) -> None:
        if not hasattr(self, "status_words"):
            return  # status bar not built yet (editor emits during setup)
        self._editor_counts = (words, chars, paras)
        self.status_words.setText(
            f"{tr(self.lang, 'status_words')}: {words}")
        self.status_chars.setText(
            f"{tr(self.lang, 'status_chars')}: {chars}")
        self.status_paras.setText(
            f"{tr(self.lang, 'editor_status_paragraphs')}: {paras}")

    # -- navigation ------------------------------------------------------
    def current_page_id(self) -> str:
        return PAGE_IDS[self.stack.currentIndex()]

    def navigate(self, page_id: str) -> None:
        if page_id not in PAGE_IDS:
            return
        self.stack.setCurrentIndex(PAGE_IDS.index(page_id))
        btn = self.nav_buttons[page_id]
        btn.blockSignals(True)
        btn.setChecked(True)
        btn.blockSignals(False)
        self.workspace_label.setText(tr(self.lang, f"nav_{page_id}"))
        page = self.pages[page_id]
        if hasattr(page, "refresh"):
            page.refresh()
        self._refresh_status_bar()

    # -- theme -----------------------------------------------------------
    def apply_theme(self, theme: str, persist: bool = True) -> None:
        from PySide6.QtWidgets import QApplication
        path = THEMES_DIR / f"{theme}.qss"
        try:
            qss = path.read_text(encoding="utf-8")
        except OSError:
            qss = ""
        QApplication.instance().setStyleSheet(qss)
        if persist:
            self.db.set_setting("theme", theme)
        idx = self.theme_combo.findData(theme)
        if idx >= 0:
            self.theme_combo.blockSignals(True)
            self.theme_combo.setCurrentIndex(idx)
            self.theme_combo.blockSignals(False)

    def _theme_picked(self, index: int) -> None:
        theme = self.theme_combo.itemData(index)
        if theme:
            self.apply_theme(theme)

    # -- language --------------------------------------------------------
    def set_language(self, code: str) -> None:
        if code not in ("en", "am"):
            return
        self.lang = code
        self.db.set_setting("language", code)
        idx = self.lang_combo.findData(code)
        if idx >= 0:
            self.lang_combo.blockSignals(True)
            self.lang_combo.setCurrentIndex(idx)
            self.lang_combo.blockSignals(False)
        self._apply_language(code)

    def _language_picked(self, index: int) -> None:
        code = self.lang_combo.itemData(index)
        if code:
            self.set_language(code)

    def _apply_language(self, lang: str) -> None:
        self.tagline_label.setText(tr(lang, "app_tagline"))
        for page_id, btn in self.nav_buttons.items():
            btn.setText(tr(lang, f"nav_{page_id}"))
        self.theme_combo.setItemText(0, tr(lang, "settings_theme_dark"))
        self.theme_combo.setItemText(1, tr(lang, "settings_theme_light"))
        self.workspace_label.setText(tr(lang, f"nav_{self.current_page_id()}"))
        for page in self.pages.values():
            if hasattr(page, "retranslate"):
                page.retranslate(lang)
        self._refresh_status_bar()

    # -- status bar ------------------------------------------------------
    def _refresh_status_bar(self) -> None:
        lang_name = dict(SUPPORTED_LANGUAGES).get(self.lang, self.lang)
        layout_key = self.db.get_setting(
            "keyboard_layout", DEFAULT_SETTINGS["keyboard_layout"])
        names = LAYOUT_NAMES.get(layout_key, LAYOUT_NAMES["amharic_phonetic"])
        layout_name = names.get(self.lang, names["en"])
        autosave = self.db.get_setting("autosave", "true") == "true"
        model = self.db.get_setting("voice_model", "") or ""

        self.status_lang.setText(f"{tr(self.lang, 'status_language')}: {lang_name}")
        self.status_keyboard.setText(
            f"{tr(self.lang, 'status_keyboard')}: {layout_name}")
        # Live counts from the editor; "—" until the editor reports any.
        words, chars, paras = getattr(self, "_editor_counts", (None, None, None))
        self.status_words.setText(
            f"{tr(self.lang, 'status_words')}: "
            f"{words if words is not None else '—'}")
        self.status_chars.setText(
            f"{tr(self.lang, 'status_chars')}: "
            f"{chars if chars is not None else '—'}")
        self.status_paras.setText(
            f"{tr(self.lang, 'editor_status_paragraphs')}: "
            f"{paras if paras is not None else '—'}")
        editor = self.pages.get("quick_typing")
        autosave_text = ""
        if editor is not None and getattr(editor, "save_status_label", None):
            autosave_text = editor.save_status_label.text()
        self.status_autosave.setText(
            f"{tr(self.lang, 'status_autosave')}: "
            f"{'On' if autosave else 'Off'}"
            + (f" — {autosave_text}" if autosave_text else ""))
        self.status_model.setText(
            f"{tr(self.lang, 'status_model')}: "
            f"{model if model else tr(self.lang, 'dash_model_none')}")
        self.keyboard_status.setText(tr(self.lang, "top_keyboard_status"))
        self.ai_status.setText(
            tr(self.lang, "top_ai_status_model", model=model)
            if model else tr(self.lang, "top_ai_status_none"))
