"""History page — the real activity log from the local database."""

from PySide6.QtWidgets import QLabel, QListWidget, QVBoxLayout, QWidget

from database.database import Database
from ui.i18n import tr


class HistoryPage(QWidget):
    def __init__(self, db: Database, lang: str = "en", parent=None):
        super().__init__(parent)
        self.db = db

        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 28, 28, 28)
        layout.setSpacing(12)

        self.title_label = QLabel()
        self.title_label.setObjectName("heading")
        layout.addWidget(self.title_label)

        self.list_widget = QListWidget()
        layout.addWidget(self.list_widget, 1)

        self.empty_label = QLabel()
        self.empty_label.setObjectName("muted")
        layout.addWidget(self.empty_label)

        self.retranslate(lang)
        self.refresh()

    def refresh(self) -> None:
        rows = self.db.list_activity(limit=50)
        self.list_widget.clear()
        for row in rows:
            detail = f" — {row['detail']}" if row["detail"] else ""
            self.list_widget.addItem(f"{row['created_at']}  {row['event']}{detail}")
        self.empty_label.setVisible(not rows)
        self.list_widget.setVisible(bool(rows))

    def retranslate(self, lang: str) -> None:
        self.title_label.setText(tr(lang, "history_title"))
        self.empty_label.setText(tr(lang, "history_empty"))
