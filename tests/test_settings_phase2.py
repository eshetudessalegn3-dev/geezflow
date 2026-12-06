"""Phase 2 settings tests: the new general sections persist and apply."""

from PySide6.QtWidgets import QApplication


def test_new_defaults_are_seeded(window, tmp_db):
    assert tmp_db.get_setting("autosave_interval") == "30"
    assert tmp_db.get_setting("notifications") == "true"
    assert tmp_db.get_setting("interface_font_size") == "13"
    assert tmp_db.get_setting("keyboard_visible") == "true"
    assert tmp_db.get_setting("keyboard_size") == "medium"
    assert tmp_db.get_setting("keyboard_layout") == "amharic_phonetic"


def test_settings_autosave_interval_and_notifications(window, tmp_db):
    window.navigate("settings")
    page = window.pages["settings"]
    page.autosave_interval_spin.setValue(60)
    assert tmp_db.get_setting("autosave_interval") == "60"
    page.notifications_check.setChecked(False)
    assert tmp_db.get_setting("notifications") == "false"
    page.notifications_check.setChecked(True)
    assert tmp_db.get_setting("notifications") == "true"


def test_settings_font_size_applies(window, tmp_db):
    window.navigate("settings")
    page = window.pages["settings"]
    page.font_size_spin.setValue(16)
    assert tmp_db.get_setting("interface_font_size") == "16"
    assert QApplication.instance().font().pointSize() == 16
    page.font_size_spin.setValue(13)  # restore for other tests
    assert QApplication.instance().font().pointSize() == 13


def test_settings_keyboard_layout_applies_to_editor(window, tmp_db):
    window.navigate("settings")
    page = window.pages["settings"]
    idx = page.layout_combo.findData("english")
    page.layout_combo.setCurrentIndex(idx)
    assert tmp_db.get_setting("keyboard_layout") == "english"
    editor = window.pages["quick_typing"]
    assert editor.keyboard.engine.layout == "english"
    assert "English" in window.status_keyboard.text()
    idx = page.layout_combo.findData("amharic_phonetic")
    page.layout_combo.setCurrentIndex(idx)
    assert editor.keyboard.engine.layout == "amharic_phonetic"


def test_settings_keyboard_visibility_and_size(window, tmp_db):
    window.navigate("settings")
    page = window.pages["settings"]
    editor = window.pages["quick_typing"]
    page.keyboard_visible_check.setChecked(False)
    assert tmp_db.get_setting("keyboard_visible") == "false"
    assert editor.keyboard.isHidden()
    page.keyboard_visible_check.setChecked(True)
    assert not editor.keyboard.isHidden()
    idx = page.keyboard_size_combo.findData("large")
    page.keyboard_size_combo.setCurrentIndex(idx)
    assert tmp_db.get_setting("keyboard_size") == "large"
    assert editor.keyboard.key_size == "large"
    idx = page.keyboard_size_combo.findData("medium")
    page.keyboard_size_combo.setCurrentIndex(idx)
