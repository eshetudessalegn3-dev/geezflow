"""Pytest fixtures: headless Qt (offscreen) + a throwaway database."""

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from PySide6.QtWidgets import QApplication

from app.application import create_app
from database.database import Database


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture()
def tmp_db(tmp_path):
    db = Database(tmp_path / "test.db")
    yield db
    db.close()


@pytest.fixture()
def window(qapp, tmp_db):
    _, db, win = create_app(db=tmp_db)
    win.show()
    yield win
    win.close()
