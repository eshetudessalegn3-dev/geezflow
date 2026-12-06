"""Home dashboard: feature cards, recents, model status, quick settings.

All sections read real data from the local database. When there is
nothing yet, they show an honest empty state — no invented documents,
transcriptions or activity.
"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from database.database import Database
from ui.i18n import LAYOUT_NAMES, tr

# (card key prefix, target page)
CARDS = [
    ("card_quick_typing", "quick_typing"),
    ("card_voice_typing", "voice_typing"),
    ("card_transcribe", "transcription"),
    ("card_write_doc", "quick_typing"),
    ("card_script_writer", "script_writer"),
    ("card_open_recent", "documents"),
]


class DashboardPage(QWidget):
    def __init__(self, db: Database, lang: str = "en",
                 on_navigate=None, on_theme_change=None,
                 on_setting_change=None, on_open_document=None, parent=None):
        super().__init__(parent)
        self.db = db
        self.lang = lang
        self.on_navigate = on_navigate
        self.on_theme_change = on_theme_change
        self.on_setting_change = on_setting_change
        self.on_open_document = on_open_document

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)

        body = QWidget()
        scroll.setWidget(body)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(28, 24, 28, 28)
        layout.setSpacing(18)

        self.heading = QLabel()
        self.heading.setObjectName("heading")
        layout.addWidget(self.heading)

        self.features_label = QLabel()
        self.features_label.setObjectName("subheading")
        layout.addWidget(self.features_label)

        grid = QGridLayout()
        grid.setSpacing(12)
        self.card_buttons: dict[str, QPushButton] = {}
        for i, (key, target) in enumerate(CARDS):
            btn = QPushButton()
            btn.setObjectName("cardButton")
            btn.setMinimumHeight(86)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, t=target: self._go(t))
            self.card_buttons[key] = btn
            grid.addWidget(btn, i // 3, i % 3)
        layout.addLayout(grid)

        # Recents: documents | transcriptions
        recents = QHBoxLayout()
        recents.setSpacing(24)

        left = QVBoxLayout()
        self.docs_label = QLabel()
        self.docs_label.setObjectName("subheading")
        left.addWidget(self.docs_label)
        self.docs_list = QListWidget()
        self.docs_list.setMinimumHeight(110)
        self.docs_list.itemClicked.connect(self._open_recent_doc)
        left.addWidget(self.docs_list)
        self.docs_empty = QLabel()
        self.docs_empty.setObjectName("muted")
        self.docs_empty.setWordWrap(True)
        left.addWidget(self.docs_empty)
        recents.addLayout(left, 1)

        right = QVBoxLayout()
        self.trans_label = QLabel()
        self.trans_label.setObjectName("subheading")
        right.addWidget(self.trans_label)
        self.trans_list = QListWidget()
        self.trans_list.setMinimumHeight(110)
        right.addWidget(self.trans_list)
        self.trans_empty = QLabel()
        self.trans_empty.setObjectName("muted")
        self.trans_empty.setWordWrap(True)
        right.addWidget(self.trans_empty)
        recents.addLayout(right, 1)

        layout.addLayout(recents)

        # Status row: keyboard layout | voice model | model status
        status = QHBoxLayout()
        status.setSpacing(24)
        self.layout_box = self._status_column(status, "dash_keyboard_layout")
        self.model_box = self._status_column(status, "dash_voice_model")
        self.model_status_box = self._status_column(status, "dash_model_status")
        layout.addLayout(status)

        # Activity
        self.activity_label = QLabel()
        self.activity_label.setObjectName("subheading")
        layout.addWidget(self.activity_label)
        self.activity_list = QListWidget()
        self.activity_list.setMinimumHeight(110)
        layout.addWidget(self.activity_list)
        self.activity_empty = QLabel()
        self.activity_empty.setObjectName("muted")
        layout.addWidget(self.activity_empty)

        # Quick settings
        self.quick_label = QLabel()
        self.quick_label.setObjectName("subheading")
        layout.addWidget(self.quick_label)
        quick = QHBoxLayout()
        self.theme_combo = QComboBox()
        self.theme_combo.addItem("Dark", "dark")
        self.theme_combo.addItem("Light", "light")
        self.theme_combo.currentIndexChanged.connect(self._theme_picked)
        quick.addWidget(self.theme_combo)
        self.autosave_check = QCheckBox()
        self.autosave_check.toggled.connect(self._autosave_toggled)
        quick.addWidget(self.autosave_check)
        quick.addStretch(1)
        layout.addLayout(quick)

        layout.addStretch(1)
        self.retranslate(lang)
        self.refresh()

    def _status_column(self, parent_layout, label_key):
        col = QVBoxLayout()
        label = QLabel()
        label.setObjectName("subheading")
        col.addWidget(label)
        value = QLabel()
        value.setObjectName("muted")
        value.setWordWrap(True)
        col.addWidget(value)
        parent_layout.addLayout(col, 1)
        return (label_key, label, value)

    def _go(self, page_id: str) -> None:
        if self.on_navigate:
            self.on_navigate(page_id)

    def _open_recent_doc(self, item) -> None:
        doc_id = item.data(Qt.UserRole)
        if doc_id is not None and self.on_open_document:
            self.on_open_document(doc_id)

    def _theme_picked(self, index: int) -> None:
        theme = self.theme_combo.itemData(index)
        if theme and self.on_theme_change:
            self.on_theme_change(theme)

    def _autosave_toggled(self, checked: bool) -> None:
        if self.on_setting_change:
            self.on_setting_change("autosave", "true" if checked else "false")

    def refresh(self) -> None:
        docs = self.db.list_documents(limit=5)
        self.docs_list.clear()
        for d in docs:
            item = QListWidgetItem(f"{d['title']}  ({d['updated_at'][:10]})")
            item.setData(Qt.UserRole, d["id"])
            self.docs_list.addItem(item)
        self.docs_list.setVisible(bool(docs))
        self.docs_empty.setVisible(not docs)

        trans = self.db.list_transcriptions(limit=5)
        self.trans_list.clear()
        for t in trans:
            self.trans_list.addItem(f"{t['title']}  [{t['status']}]")
        self.trans_list.setVisible(bool(trans))
        self.trans_empty.setVisible(not trans)

        rows = self.db.list_activity(limit=5)
        self.activity_list.clear()
        for r in rows:
            detail = f" — {r['detail']}" if r["detail"] else ""
            self.activity_list.addItem(f"{r['created_at']}  {r['event']}{detail}")
        self.activity_list.setVisible(bool(rows))
        self.activity_empty.setVisible(not rows)

        layout_key = self.db.get_setting("keyboard_layout", "amharic_phonetic")
        names = LAYOUT_NAMES.get(layout_key, LAYOUT_NAMES["amharic_phonetic"])
        self.layout_box[2].setText(names.get(self.lang, names["en"]))

        model = self.db.get_setting("voice_model", "") or ""
        self.model_box[2].setText(model if model else tr(self.lang, "dash_model_none"))
        self.model_status_box[2].setText(
            tr(self.lang, "dash_model_none_hint") if not model else model
        )

        theme = self.db.get_setting("theme", "dark")
        idx = self.theme_combo.findData(theme)
        if idx >= 0:
            self.theme_combo.blockSignals(True)
            self.theme_combo.setCurrentIndex(idx)
            self.theme_combo.blockSignals(False)
        autosave = self.db.get_setting("autosave", "true") == "true"
        self.autosave_check.blockSignals(True)
        self.autosave_check.setChecked(autosave)
        self.autosave_check.blockSignals(False)

    def retranslate(self, lang: str) -> None:
        self.lang = lang
        self.heading.setText(tr(lang, "dash_title"))
        self.features_label.setText(tr(lang, "dash_features"))
        for key, btn in self.card_buttons.items():
            btn.setText(
                f"<b>{tr(lang, key)}</b><br>"
                f"<span style='color:gray'>{tr(lang, key + '_desc')}</span>"
            )
        self.docs_label.setText(tr(lang, "dash_recent_docs"))
        self.docs_empty.setText(tr(lang, "dash_empty_docs"))
        self.trans_label.setText(tr(lang, "dash_recent_trans"))
        self.trans_empty.setText(tr(lang, "dash_empty_trans"))
        self.activity_label.setText(tr(lang, "dash_activity"))
        self.activity_empty.setText(tr(lang, "dash_empty_activity"))
        self.quick_label.setText(tr(lang, "dash_quick_settings"))
        self.autosave_check.setText(tr(lang, "settings_autosave"))
        for label_key, label, _ in (
            self.layout_box, self.model_box, self.model_status_box,
        ):
            label.setText(tr(lang, label_key))
        self.theme_combo.setItemText(0, tr(lang, "settings_theme_dark"))
        self.theme_combo.setItemText(1, tr(lang, "settings_theme_light"))
        self.refresh()
