"""Phase 2 editor tests: typing, undo/redo, find/replace, counts,
autosave round-trip + recovery, export, focus mode, status bar wiring."""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest


def _editor(window):
    window.navigate("quick_typing")
    return window.pages["quick_typing"]


def test_typing_counts_english_and_amharic(window):
    editor = _editor(window)
    editor.editor.setPlainText("Hello world\n\nSecond paragraph here")
    words, chars, paras = editor.update_counts()
    assert (words, paras) == (5, 2)
    assert chars == len("Hello world\n\nSecond paragraph here")
    assert "Words: 5" in window.status_words.text()
    assert "Chars: 34" in window.status_chars.text()

    editor.editor.setPlainText("ሰላም ዓለም")
    words, chars, paras = editor.update_counts()
    assert words == 2
    assert chars == 7
    assert paras == 1


def test_counts_empty_document(window):
    editor = _editor(window)
    editor.editor.setPlainText("")
    assert editor.update_counts() == (0, 0, 0)
    editor.editor.setPlainText("   \n\n  ")
    assert editor.update_counts() == (0, 7, 0)


def test_typing_undo_redo(window):
    editor = _editor(window)
    # Phase 4: physical keys compose through the phonetic engine in
    # the Amharic layout, so this undo/redo test types in English.
    window.set_input_language("english")
    editor.editor.setFocus()
    QTest.keyClicks(editor.editor, "hello")
    assert editor.editor.toPlainText() == "hello"
    QTest.mouseClick(editor.undo_btn, Qt.LeftButton)
    assert editor.editor.toPlainText() == ""
    QTest.mouseClick(editor.redo_btn, Qt.LeftButton)
    assert editor.editor.toPlainText() == "hello"


def test_find_next_previous_and_wrap(window):
    editor = _editor(window)
    editor.editor.setPlainText("foo bar foo baz foo")
    editor.find_edit.setText("foo")
    assert editor.find_next() is True
    assert editor.editor.textCursor().selectedText() == "foo"
    assert editor.find_next() is True
    assert editor.find_next() is True
    # Wrap-around: after the last match, the next find starts over.
    assert editor.find_next() is True
    assert editor.find_previous() is True
    editor.find_edit.setText("missing")
    assert editor.find_next() is False
    assert "Not found" in editor.find_status.text()


def test_replace_one_and_replace_all(window):
    editor = _editor(window)
    editor.editor.setPlainText("foo bar foo")
    editor.find_edit.setText("foo")
    editor.replace_edit.setText("baz")
    editor.find_next()
    assert editor.replace_one() is True
    assert editor.editor.toPlainText() == "baz bar foo"
    assert editor.replace_all() == 1
    assert editor.editor.toPlainText() == "baz bar baz"
    assert "1 replacement" in editor.find_status.text()


def test_autosave_round_trip_and_recovery(window, tmp_db):
    editor = _editor(window)
    editor.title_edit.setText("Autosave Test")
    editor.editor.setPlainText("ሰላም ዓለም — autosaved draft")
    doc_id = editor.autosave_now()
    assert doc_id is not None
    saved = tmp_db.get_document(doc_id)
    assert saved["title"] == "Autosave Test"
    assert saved["content"] == "ሰላም ዓለም — autosaved draft"
    assert "Autosaved" in editor.save_status_label.text()

    # Recovery: a fresh editor state loads the autosaved draft back.
    editor.confirm_handler = lambda title, text: True
    assert editor.new_document() is True
    assert editor.editor.toPlainText() == ""
    assert editor.open_document(doc_id) is True
    assert editor.editor.toPlainText() == "ሰላም ዓለም — autosaved draft"
    assert editor.title_edit.text() == "Autosave Test"


def test_autosave_off_saves_nothing(window, tmp_db):
    editor = _editor(window)
    tmp_db.set_setting("autosave", "false")
    editor.editor.setPlainText("should not be saved")
    assert editor.autosave_now() is None
    assert tmp_db.list_documents() == []
    tmp_db.set_setting("autosave", "true")


def test_save_and_save_as(window, tmp_db):
    editor = _editor(window)
    editor.title_edit.setText("First Title")
    editor.editor.setPlainText("content one")
    doc_id = editor.save()
    assert tmp_db.get_document(doc_id)["title"] == "First Title"
    new_id = editor.save_as_with_title("Second Title")
    assert new_id != doc_id
    assert tmp_db.get_document(new_id)["title"] == "Second Title"
    assert tmp_db.list_documents(limit=10) and len(tmp_db.list_documents()) == 2


def test_export_txt_and_docx(window, tmp_path):
    editor = _editor(window)
    editor.editor.setPlainText("Line one\nLine two")
    txt = editor.export_txt(tmp_path / "out.txt")
    assert txt.read_text(encoding="utf-8") == "Line one\nLine two"
    docx_path = editor.export_docx(tmp_path / "out.docx")
    from docx import Document
    doc = Document(str(docx_path))
    assert [p.text for p in doc.paragraphs] == ["Line one", "Line two"]


def test_focus_mode_hides_sidebar(window):
    editor = _editor(window)
    editor.set_focus_mode(True)
    assert window.sidebar_widget.isHidden()
    editor.set_focus_mode(False)
    assert not window.sidebar_widget.isHidden()


def test_font_size_and_line_spacing(window):
    editor = _editor(window)
    editor.editor.setPlainText("keep me")
    editor.font_spin.setValue(20)
    assert editor.editor.font().pointSize() == 20
    editor.set_line_spacing(1.5)
    assert editor.editor.toPlainText() == "keep me"
