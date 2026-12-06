"""Phase 2 keyboard tests: engine direct-insertion behaviour and
on-screen keyboard clicks inserting real text in the editor."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from engine.keyboard.engine import KeyboardEngine


# -- engine -------------------------------------------------------------
def test_engine_direct_insertion():
    engine = KeyboardEngine(layout="english")
    engine.press_key("h")
    assert engine.commit() == "h"
    engine.press_key("i")
    assert engine.commit() == "i"
    assert engine.commit() == ""  # nothing queued


def test_engine_shift_is_one_shot_and_caps_latches():
    engine = KeyboardEngine(layout="english")
    engine.press_key("Shift")
    engine.press_key("a")
    assert engine.commit() == "A"
    engine.press_key("b")
    assert engine.commit() == "b"  # shift cleared after one key
    engine.press_key("CapsLock")
    engine.press_key("c")
    assert engine.commit() == "C"
    engine.press_key("d")
    assert engine.commit() == "D"
    engine.press_key("CapsLock")
    engine.press_key("e")
    assert engine.commit() == "e"


def test_engine_shifted_digits_and_punctuation():
    engine = KeyboardEngine(layout="english")
    engine.press_key("Shift")
    engine.press_key("1")
    assert engine.commit() == "!"
    engine.press_key("Shift")
    engine.press_key("/")
    assert engine.commit() == "?"


def test_engine_backspace_consumes_queue_only():
    engine = KeyboardEngine(layout="english")
    assert engine.backspace() is False  # empty queue: editor must delete
    engine.press_key("x")
    assert engine.backspace() is True   # queued char consumed
    assert engine.commit() == ""


def test_engine_special_keys():
    engine = KeyboardEngine(layout="english")
    engine.press_key("Enter")
    assert engine.commit() == "\n"
    engine.press_key("Space")
    assert engine.commit() == " "
    engine.press_key("Tab")
    assert engine.commit() == "\t"
    engine.press_key("Escape")
    assert engine.commit() == ""
    engine.press_key("Left")
    assert engine.commit() == ""


def test_engine_amharic_phonetic_labels_direct():
    # Phase 3: composition, not direct insertion. A bare key stays
    # pending (it could still take a vowel); the 6th-order form appears
    # on a boundary (Space) or an explicit flush().
    engine = KeyboardEngine(layout="amharic_phonetic")
    engine.press_key("h")
    assert engine.commit() == ""          # "h" is pending, not final
    assert engine.pending_raw == "h"
    assert engine.pending_text == "\u1205"  # h -> ህ (6th order preview)
    engine.press_key("Space")
    assert engine.commit() == "\u1205 "   # flushed by the boundary
    engine.press_key("l")
    engine.press_key("e")
    assert engine.commit() == "\u1208"   # le -> ለ (final: no longer key)
    engine.press_key("1")
    assert engine.commit() == "1"  # digits unchanged
    assert engine.display_label("h") == "\u1205"  # 6th-order key label
    with pytest.raises(ValueError):
        engine.set_layout("klingon")
    engine.set_layout("english")
    engine.press_key("h")
    assert engine.commit() == "h"


# -- on-screen keyboard ---------------------------------------------------
def _editor_with_english_keyboard(window):
    window.navigate("quick_typing")
    editor = window.pages["quick_typing"]
    editor.keyboard.set_layout("english")
    editor.editor.setFocus()
    return editor


def _click_key(editor, key_id):
    btn = editor.keyboard.key_buttons[key_id][0]
    QTest.mouseClick(btn, Qt.LeftButton)


def test_keyboard_clicks_insert_characters(window):
    editor = _editor_with_english_keyboard(window)
    for key in ("h", "e", "l", "l", "o"):
        _click_key(editor, key)
    assert editor.editor.toPlainText() == "hello"


def test_keyboard_shift_caps_backspace_space_enter(window):
    editor = _editor_with_english_keyboard(window)
    _click_key(editor, "Shift")
    _click_key(editor, "a")
    _click_key(editor, "b")       # shift was one-shot
    _click_key(editor, "Space")
    _click_key(editor, "CapsLock")
    _click_key(editor, "c")
    _click_key(editor, "CapsLock")
    _click_key(editor, "Backspace")  # deletes the "C"
    _click_key(editor, "Enter")
    _click_key(editor, "d")
    assert editor.editor.toPlainText() == "Ab \nd"


def test_keyboard_amharic_layout_inserts_syllable(window):
    editor = _editor_with_english_keyboard(window)
    editor.keyboard.set_layout("amharic_phonetic")
    # Key labels are the 6th-order (bare) fidel from the layout data.
    assert editor.keyboard.key_buttons["h"][0].text() == "\u1205"
    _click_key(editor, "h")
    # Bare "h" is pending, not in the editor yet; the pending line shows it.
    assert editor.editor.toPlainText() == ""
    assert editor.keyboard.pending_label.text() == "Pending: \u1205  (h)"
    _click_key(editor, "e")
    assert editor.editor.toPlainText() == "\u1200"  # he -> ሀ
    assert editor.keyboard.pending_label.text() == ""


def test_keyboard_size_change(window):
    editor = _editor_with_english_keyboard(window)
    editor.keyboard.set_key_size("large")
    assert editor.keyboard.key_size == "large"
    assert editor.keyboard.key_buttons["a"][0].minimumHeight() == 52
    editor.keyboard.set_key_size("small")
    assert editor.keyboard.key_buttons["a"][0].minimumHeight() == 30


def test_floating_keyboard_window(window):
    editor = _editor_with_english_keyboard(window)
    editor.show_floating_keyboard()
    floating = editor._floating
    assert floating is not None
    assert floating.isVisible()
    # Clicking a floating key inserts into the same editor.
    btn = floating.keyboard.key_buttons["x"][0]
    QTest.mouseClick(btn, Qt.LeftButton)
    assert editor.editor.toPlainText() == "x"
    # Always-on-top toggle works and closing hides (not destroys) it.
    floating.on_top_check.setChecked(True)
    assert bool(floating.windowFlags() & Qt.WindowStaysOnTopHint)
    floating.close()
    assert not floating.isVisible()
    editor.show_floating_keyboard()  # reopenable
    assert floating.isVisible()
    floating.close()
