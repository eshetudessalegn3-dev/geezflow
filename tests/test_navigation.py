"""Navigation tests: sidebar buttons switch pages; dashboard cards navigate."""

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from app.configuration import PAGE_IDS


def test_sidebar_navigates_to_every_page(window):
    for page_id in PAGE_IDS:
        QTest.mouseClick(window.nav_buttons[page_id], Qt.LeftButton)
        assert window.current_page_id() == page_id
        assert window.stack.currentWidget() is window.pages[page_id]
        assert window.nav_buttons[page_id].isChecked()


def test_sidebar_starts_on_default_workspace(window):
    # Fresh db -> default_workspace is "home".
    assert window.current_page_id() == "home"


def test_dashboard_cards_navigate(window):
    window.navigate("home")
    dashboard = window.pages["home"]
    expected = {
        "card_quick_typing": "quick_typing",
        "card_voice_typing": "voice_typing",
        "card_transcribe": "transcription",
        "card_write_doc": "quick_typing",
        "card_script_writer": "script_writer",
        "card_open_recent": "documents",
    }
    for key, target in expected.items():
        window.navigate("home")
        QTest.mouseClick(dashboard.card_buttons[key], Qt.LeftButton)
        assert window.current_page_id() == target, key


def test_unknown_page_is_ignored(window):
    before = window.current_page_id()
    window.navigate("not_a_page")
    assert window.current_page_id() == before
