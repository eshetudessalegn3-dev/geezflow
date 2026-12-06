"""Theme + language tests: switching applies immediately and persists."""

from PySide6.QtWidgets import QApplication


def test_theme_switch_applies_stylesheet_and_persists(window, tmp_db):
    window.apply_theme("light")
    sheet = QApplication.instance().styleSheet()
    assert "#f5f5f7" in sheet  # light background marker
    assert tmp_db.get_setting("theme") == "light"

    window.apply_theme("dark")
    sheet = QApplication.instance().styleSheet()
    assert "#1e1e24" in sheet  # dark background marker
    assert tmp_db.get_setting("theme") == "dark"


def test_theme_persists_across_reopen(tmp_path, qapp):
    from app.application import create_app
    from database.database import Database

    db = Database(tmp_path / "t.db")
    _, _, win = create_app(db=db)
    win.apply_theme("light")
    win.close()
    db.close()

    db2 = Database(tmp_path / "t.db")
    assert db2.get_setting("theme") == "light"
    _, _, win2 = create_app(db=db2)
    assert "#f5f5f7" in QApplication.instance().styleSheet()
    win2.close()
    db2.close()


def test_language_switch_relabels_sidebar(window):
    window.set_language("am")
    assert window.nav_buttons["home"].text() == "መነሻ"
    assert window.nav_buttons["settings"].text() == "ቅንብሮች"
    assert window.db.get_setting("language") == "am"

    window.set_language("en")
    assert window.nav_buttons["home"].text() == "Home"
    assert window.nav_buttons["settings"].text() == "Settings"


def test_settings_page_writes_through(window, tmp_db):
    window.navigate("settings")
    page = window.pages["settings"]
    page.autosave_check.setChecked(False)
    assert tmp_db.get_setting("autosave") == "false"
    page.autosave_check.setChecked(True)
    assert tmp_db.get_setting("autosave") == "true"
