"""GeezFlow application bootstrap.

Creates the QApplication, the local database (applying defaults on
first run), the main window, and logs a real "Application started"
activity event. No AI model is loaded at startup — models are loaded
on demand in Phase 5.
"""

import sys

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QApplication

from app._version import __version__
from app.configuration import APP_NAME, DEFAULT_SETTINGS, ORG_NAME, db_path
from database.database import Database
from ui.main_window import MainWindow


def create_app(db: Database | None = None) -> tuple[QApplication, Database, MainWindow]:
    """Build the app without starting the event loop (used by tests too)."""
    QCoreApplication.setOrganizationName(ORG_NAME)
    QCoreApplication.setApplicationName(APP_NAME)
    app = QApplication.instance() or QApplication(sys.argv)

    own_db = db is None
    if own_db:
        db = Database(db_path())
    assert db is not None
    for key, value in DEFAULT_SETTINGS.items():
        if db.get_setting(key) is None:
            db.set_setting(key, value)

    window = MainWindow(db)
    return app, db, window


def main() -> int:
    app, db, window = create_app()
    db.log_activity("Application started", f"GeezFlow {__version__}")
    window.show()
    try:
        return app.exec()
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
