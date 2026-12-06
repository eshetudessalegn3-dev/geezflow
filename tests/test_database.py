"""Database tests: settings persist across restarts; scaffolds work."""

from pathlib import Path

from database.database import Database


def test_settings_round_trip(tmp_path):
    path = tmp_path / "a.db"
    db = Database(path)
    db.set_setting("theme", "light")
    db.set_setting("language", "am")
    db.close()

    db2 = Database(path)
    assert db2.get_setting("theme") == "light"
    assert db2.get_setting("language") == "am"
    assert db2.get_setting("missing_key", "fallback") == "fallback"
    db2.close()


def test_settings_overwrite(tmp_path):
    db = Database(tmp_path / "b.db")
    db.set_setting("theme", "dark")
    db.set_setting("theme", "light")
    assert db.get_setting("theme") == "light"
    assert db.get_all_settings()["theme"] == "light"
    db.close()


def test_documents_scaffold(tmp_path):
    db = Database(tmp_path / "c.db")
    assert db.list_documents() == []
    doc_id = db.create_document("ሰላም ዓለም", content="ሙከራ")
    docs = db.list_documents()
    assert len(docs) == 1
    assert docs[0]["title"] == "ሰላም ዓለም"
    assert db.get_document(doc_id)["content"] == "ሙከራ"
    db.delete_document(doc_id)
    assert db.list_documents() == []
    db.close()


def test_transcriptions_scaffold_empty(tmp_path):
    db = Database(tmp_path / "d.db")
    assert db.list_transcriptions() == []
    db.close()


def test_activity_log(tmp_path):
    db = Database(tmp_path / "e.db")
    assert db.list_activity() == []
    db.log_activity("Application started", "test")
    rows = db.list_activity()
    assert len(rows) == 1
    assert rows[0]["event"] == "Application started"
    db.close()
