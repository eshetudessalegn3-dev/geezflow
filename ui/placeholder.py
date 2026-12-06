"""Placeholder pages for workspaces built in later phases.

Every placeholder is honest: it names the workspace, says what it will
do, and says which phase builds it. Nothing here pretends to work.
"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from ui.i18n import tr

# phase -> (title key, description, phase number) is supplied by the caller.
# Phase 7 built the last two placeholders (Script Writer, Dictionary),
# so this is now empty — kept (with the class) for any future phase
# that needs an honest placeholder again.
PLACEHOLDER_INFO = {}


class PlaceholderPage(QWidget):
    """A real page that honestly says its workspace is not built yet."""

    def __init__(self, page_id: str, lang: str = "en", parent=None):
        super().__init__(parent)
        self.page_id = page_id
        title_key, description, phase = PLACEHOLDER_INFO[page_id]
        self._title_key = title_key
        self._description = description
        self._phase = phase

        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignTop)
        layout.setContentsMargins(28, 28, 28, 28)
        layout.setSpacing(12)

        self.title_label = QLabel()
        self.title_label.setObjectName("heading")
        layout.addWidget(self.title_label)

        self.desc_label = QLabel(description)
        self.desc_label.setWordWrap(True)
        self.desc_label.setObjectName("muted")
        layout.addWidget(self.desc_label)

        self.phase_label = QLabel()
        self.phase_label.setObjectName("muted")
        layout.addWidget(self.phase_label)

        layout.addStretch(1)
        self.retranslate(lang)

    def retranslate(self, lang: str) -> None:
        self.title_label.setText(tr(lang, self._title_key))
        self.phase_label.setText(tr(lang, "placeholder_coming", phase=self._phase))
