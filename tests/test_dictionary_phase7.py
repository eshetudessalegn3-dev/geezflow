"""Phase 7 tests: personal dictionary, editor suggestions +
abbreviations + opt-in autocorrect, transcription correction
suggestions, Script Writer. Headless (QT_QPA_PLATFORM=offscreen)."""

import json
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtTest import QTest

from engine.dictionary import (
    PersonalDictionary,
    export_dictionary,
    find_correction_suggestions,
    import_dictionary,
)
from tests.fixtures.fetch_fixtures import write_tone_wav


# -- helpers ---------------------------------------------------------------

def _seed_dictionary(db):
    """A small dictionary covering every entry type."""
    d = PersonalDictionary(db)
    d.add("selam", "word", note="greeting")
    d.add("Selamawit", "name")
    d.add("geez", "term")
    d.add("betam tiru new", "expression")
    d.add("btw", "abbreviation", "by the way")
    d.add("teh", "correction", "the")
    d.add("ሰላም", "word")
    return d


def _english_editor(window):
    window.set_input_language("english")
    window.navigate("quick_typing")
    editor = window.pages["quick_typing"]
    editor.confirm_handler = lambda title, text: True
    editor.new_document()
    editor.editor.setFocus()
    return editor


# -- engine: CRUD -----------------------------------------------------------

def test_dictionary_starts_empty(tmp_db):
    d = PersonalDictionary(tmp_db)
    assert d.count() == 0
    assert d.list() == []
    assert d.suggestions_for("sel") == []


def test_dictionary_crud(tmp_db):
    d = PersonalDictionary(tmp_db)
    entry_id = d.add("selam", "word", note="greeting")
    assert d.count() == 1
    entry = d.get(entry_id)
    assert entry["term"] == "selam" and entry["entry_type"] == "word"
    assert entry["note"] == "greeting" and entry["created_at"]
    assert d.update(entry_id, term="selamta", note="") is True
    assert d.get(entry_id)["term"] == "selamta"
    assert d.update(99999, term="x") is False
    assert d.delete(entry_id) is True
    assert d.get(entry_id) is None
    assert d.delete(entry_id) is False
    assert d.count() == 0


def test_dictionary_rejects_empty_term_and_bad_type(tmp_db):
    d = PersonalDictionary(tmp_db)
    with pytest.raises(ValueError):
        d.add("   ", "word")
    with pytest.raises(ValueError):
        d.add("hello", "not-a-type")
    with pytest.raises(ValueError):
        d.update(d.add("ok", "word"), term="  ")


def test_dictionary_search_and_filter(tmp_db):
    d = _seed_dictionary(tmp_db)
    assert len(d.list()) == 7
    assert [e["term"] for e in d.list(entry_type="abbreviation")] == ["btw"]
    assert [e["term"] for e in d.list(entry_type="correction")] == ["teh"]
    assert [e["term"] for e in d.search("selam")] == ["Selamawit", "selam"]
    assert [e["term"] for e in d.search("greeting")] == ["selam"]
    assert [e["term"] for e in d.search("by the way")] == ["btw"]
    assert d.search("zzz-no-match") == []
    assert d.list(entry_type="word", query="ሰ") == [
        e for e in d.list(entry_type="word") if e["term"] == "ሰላም"]


# -- engine: suggestions / abbreviations / corrections ----------------------

def test_suggestions_prefix_and_case(tmp_db):
    d = _seed_dictionary(tmp_db)
    assert [e["term"] for e in d.suggestions_for("sel")] == [
        "selam", "Selamawit"]
    # Case-insensitive for Latin.
    assert [e["term"] for e in d.suggestions_for("SEL")] == [
        "selam", "Selamawit"]
    assert [e["term"] for e in d.suggestions_for("ሰ")] == ["ሰላም"]
    assert d.suggestions_for("") == []
    assert d.suggestions_for("zzz") == []


def test_abbreviation_exact_match_only(tmp_db):
    d = _seed_dictionary(tmp_db)
    assert d.abbreviation_expansion("btw") == "by the way"
    assert d.abbreviation_expansion("BTW") == "by the way"
    # A prefix of an abbreviation is NOT an expansion.
    assert d.abbreviation_expansion("bt") is None
    assert d.abbreviation_expansion("btww") is None
    # The exact abbreviation is offered first in suggestions.
    first = d.suggestions_for("btw")[0]
    assert first["entry_type"] == "abbreviation"


def test_correction_matching_and_capitalisation(tmp_db):
    d = _seed_dictionary(tmp_db)
    assert d.correct_word("teh") == "the"
    assert d.correct_word("Teh") == "The"
    assert d.correct_word("TEH") == "the"  # all-caps is not re-capitalised
    assert d.correct_word("the") is None
    assert d.correct_word("te") is None  # no partial-word matching


def test_find_correction_suggestions(tmp_db):
    d = _seed_dictionary(tmp_db)
    found = find_correction_suggestions(
        "teh cat sat on teh mat", d)
    assert [(s.wrong, s.correct) for s in found] == [
        ("teh", "the"), ("teh", "the")]
    assert found[0].start == 0 and found[0].end == 3
    assert "teh cat" in found[0].context
    # Whole-word only: "teh" inside another word does not match.
    assert find_correction_suggestions("tehnique", d) == []
    # Ethiopic words are found too.
    d.add("ሰላም", "correction", "ሰላምታ")
    found = find_correction_suggestions("ሰላም ዓለም", d)
    assert [(s.wrong, s.correct) for s in found] == [("ሰላም", "ሰላምታ")]


# -- engine: import / export round-trip --------------------------------------

def test_import_export_json_round_trip(tmp_db, tmp_path):
    d = _seed_dictionary(tmp_db)
    path = tmp_path / "dict.json"
    export_dictionary(d, path, fmt="json")
    data = json.loads(path.read_text(encoding="utf-8"))
    assert len(data) == 7
    assert any(r["term"] == "ሰላም" and r["type"] == "word" for r in data)
    assert any(r["term"] == "btw" and r["expansion"] == "by the way"
               for r in data)
    # Into a fresh database: identical entries back.
    from database.database import Database
    db2 = Database(tmp_path / "other.db")
    d2 = PersonalDictionary(db2)
    report = import_dictionary(d2, path)
    assert report == {"imported": 7, "skipped": 0, "errors": []}
    assert d2.count() == 7
    assert d2.abbreviation_expansion("btw") == "by the way"
    assert d2.correct_word("teh") == "the"
    db2.close()


def test_import_export_csv_round_trip(tmp_db, tmp_path):
    d = _seed_dictionary(tmp_db)
    path = tmp_path / "dict.csv"
    export_dictionary(d, path, fmt="csv")
    from database.database import Database
    db2 = Database(tmp_path / "other.db")
    d2 = PersonalDictionary(db2)
    report = import_dictionary(d2, path)
    assert report["imported"] == 7 and report["errors"] == []
    assert d2.count() == 7
    db2.close()


def test_import_skips_duplicates_and_bad_rows(tmp_db, tmp_path):
    d = _seed_dictionary(tmp_db)
    path = tmp_path / "dict.json"
    path.write_text(json.dumps([
        {"term": "btw", "type": "abbreviation", "expansion": "by the way"},
        {"term": "new-word", "type": "word"},
        {"term": "", "type": "word"},
        {"term": "bad", "type": "nope"},
    ], ensure_ascii=False), encoding="utf-8")
    report = import_dictionary(d, path)
    assert report["imported"] == 1
    assert report["skipped"] == 3
    assert len(report["errors"]) == 1
    assert d.count() == 8


# -- editor: suggestions + abbreviations (explicit accept only) --------------

def test_editor_suggestion_popup_accept_with_tab(window, tmp_db):
    _seed_dictionary(tmp_db)
    editor = _english_editor(window)
    QTest.keyClicks(editor.editor, "sel")
    assert editor.suggestion_popup.isVisible()
    assert "selam" in editor.suggestion_popup.item(0).text()
    QTest.keyClick(editor.editor, Qt.Key_Tab)
    assert editor.editor.toPlainText() == "selam"
    assert not editor.suggestion_popup.isVisible()


def test_editor_abbreviation_expansion_explicit_only(window, tmp_db):
    _seed_dictionary(tmp_db)
    editor = _english_editor(window)
    QTest.keyClicks(editor.editor, "btw")
    assert editor.suggestion_popup.isVisible()
    # The popup shows exactly what will be inserted.
    assert "by the way" in editor.suggestion_popup.item(0).text()
    # Nothing has changed yet: the text is still the abbreviation.
    assert editor.editor.toPlainText() == "btw"
    QTest.keyClick(editor.editor, Qt.Key_Tab)
    assert editor.editor.toPlainText() == "by the way"
    # Escape dismisses without inserting anything.
    editor.editor.setPlainText("")
    editor.editor.setFocus()
    QTest.keyClicks(editor.editor, "btw")
    assert editor.suggestion_popup.isVisible()
    QTest.keyClick(editor.editor, Qt.Key_Escape)
    assert editor.editor.toPlainText() == "btw"
    assert not editor.suggestion_popup.isVisible()


def test_editor_suggestion_undo_restores_typed_word(window, tmp_db):
    _seed_dictionary(tmp_db)
    editor = _english_editor(window)
    QTest.keyClicks(editor.editor, "sel")
    QTest.keyClick(editor.editor, Qt.Key_Tab)
    assert editor.editor.toPlainText() == "selam"
    editor.editor.undo()
    assert editor.editor.toPlainText() == "sel"


def test_editor_no_suggestions_when_dictionary_empty(window):
    editor = _english_editor(window)
    QTest.keyClicks(editor.editor, "hello")
    assert not editor.suggestion_popup.isVisible()
    assert editor.editor.toPlainText() == "hello"


# -- editor: autocorrect (opt-in, default OFF) --------------------------------

def test_autocorrect_default_is_off(tmp_db):
    # Fresh database: the seeded default is false.
    from app.configuration import DEFAULT_SETTINGS
    assert DEFAULT_SETTINGS["autocorrect"] == "false"
    assert tmp_db.get_setting("autocorrect") is None  # not seeded yet


def test_autocorrect_off_changes_nothing(window, tmp_db):
    _seed_dictionary(tmp_db)
    assert tmp_db.get_setting("autocorrect", "false") == "false"
    editor = _english_editor(window)
    QTest.keyClicks(editor.editor, "teh ")
    assert editor.editor.toPlainText() == "teh "


def test_autocorrect_on_corrects_and_undo_restores(window, tmp_db):
    _seed_dictionary(tmp_db)
    tmp_db.set_setting("autocorrect", "true")
    editor = _english_editor(window)
    QTest.keyClicks(editor.editor, "teh ")
    assert editor.editor.toPlainText() == "the "
    # Ctrl+Z restores the original text — and autocorrect must NOT
    # immediately re-apply the correction it just undid.
    QTest.keyClick(editor.editor, Qt.Key_Z, Qt.ControlModifier)
    assert editor.editor.toPlainText() == "teh "


def test_autocorrect_only_applies_own_rules(window, tmp_db):
    _seed_dictionary(tmp_db)
    tmp_db.set_setting("autocorrect", "true")
    editor = _english_editor(window)
    QTest.keyClicks(editor.editor, "hello world ")
    assert editor.editor.toPlainText() == "hello world "


def test_autocorrect_toggle_in_settings(window, tmp_db):
    window.navigate("settings")
    page = window.pages["settings"]
    assert page.autocorrect_check.isChecked() is False
    page.autocorrect_check.setChecked(True)
    assert tmp_db.get_setting("autocorrect") == "true"
    page.autocorrect_check.setChecked(False)
    assert tmp_db.get_setting("autocorrect") == "false"


# -- dictionary page -----------------------------------------------------------

def test_dictionary_page_lists_filters_and_test_area(window, tmp_db):
    _seed_dictionary(tmp_db)
    window.navigate("dictionary")
    page = window.pages["dictionary"]
    assert page.list_widget.count() == 7
    assert page.empty_label.isHidden()
    idx = page.type_combo.findData("abbreviation")
    page.type_combo.setCurrentIndex(idx)
    assert page.list_widget.count() == 1
    assert "by the way" in page.list_widget.item(0).text()
    idx = page.type_combo.findData("")
    page.type_combo.setCurrentIndex(idx)
    page.search_edit.setText("selam")
    assert page.list_widget.count() == 2
    page.search_edit.setText("")
    assert page.list_widget.count() == 7
    # Test area: abbreviation preview shows exactly what is inserted.
    page.test_edit.setText("btw")
    assert "by the way" in page.test_results.toPlainText()
    page.test_edit.setText("zzz")
    assert "No match" in page.test_results.toPlainText()


def test_dictionary_page_empty_state(window, tmp_db):
    window.navigate("dictionary")
    page = window.pages["dictionary"]
    assert page.list_widget.count() == 0
    assert page.empty_label.isVisible()
    assert "no built-in" in page.empty_label.text().lower()


def test_dictionary_page_delete_needs_confirmation(window, tmp_db):
    d = _seed_dictionary(tmp_db)
    window.navigate("dictionary")
    page = window.pages["dictionary"]
    assert page.list_widget.count() == 7
    page.list_widget.setCurrentRow(0)
    page.confirm_handler = lambda title, text: False
    page._delete_selected()
    assert d.count() == 7
    page.confirm_handler = lambda title, text: True
    page._delete_selected()
    assert d.count() == 6


def test_dictionary_page_import_export_round_trip(window, tmp_db, tmp_path):
    _seed_dictionary(tmp_db)
    window.navigate("dictionary")
    page = window.pages["dictionary"]
    out = tmp_path / "export.json"
    page.export_to("json", out)
    assert json.loads(out.read_text(encoding="utf-8")) != []
    # Delete everything, then re-import the export.
    for entry in list(page.dictionary.list()):
        page.dictionary.delete(entry["id"])
    assert page.dictionary.count() == 0
    report = page.import_file(out)
    assert report["imported"] == 7
    assert page.dictionary.count() == 7
    page.refresh()
    assert page.list_widget.count() == 7
    csv_out = tmp_path / "export.csv"
    page.export_to("csv", csv_out)
    assert "btw" in csv_out.read_text(encoding="utf-8")


# -- transcription correction suggestions --------------------------------------

def _transcription_page_with_segments(window, tmp_db):
    """A saved project with two segments, one containing 'teh'.

    Phase 9: the project only needs a real audio file path +
    duration metadata — a GENERATED tone WAV (7.88 s) replaces
    the real FLEURS clip; the dictionary check never listens
    to the audio.
    """
    from engine.transcription.project import TranscriptionProject
    from engine.voice.asr import TranscriptionSegment
    tone = write_tone_wav(tmp_db.path.parent / "phase7-check.wav",
                          duration=7.88)
    project = TranscriptionProject.create_from_file(
        "Phase 7 check", tone, 7.88, "wav")
    project.save_new(tmp_db)
    project.chunks[0].status = "done"
    project.chunks[0].segments = [
        TranscriptionSegment(0.0, 2.0, "teh cat sat"),
        TranscriptionSegment(2.0, 4.0, "teh dog ran"),
    ]
    project.save_chunk(tmp_db, project.chunks[0])
    project.save_transcript(tmp_db)
    window.navigate("transcription")
    page = window.pages["transcription"]
    assert page.open_project(project.id) is True
    return page, project


def test_transcription_check_lists_suggestions(window, tmp_db):
    _seed_dictionary(tmp_db)
    page, project = _transcription_page_with_segments(window, tmp_db)
    suggestions = page.check_against_dictionary()
    assert len(suggestions) == 2
    assert all(s["wrong"] == "teh" and s["correct"] == "the"
               for s in suggestions)
    assert page.dict_list.count() == 2
    # The pre-correction text is preserved in the project record.
    row = tmp_db.get_transcription_project(project.id)
    original = json.loads(row["pre_correction_transcript"])
    assert original == ["teh cat sat", "teh dog ran"]
    # Checking alone changes nothing.
    assert page.transcript_text().startswith("teh cat sat")


def test_transcription_accept_reject_restore(window, tmp_db):
    _seed_dictionary(tmp_db)
    page, project = _transcription_page_with_segments(window, tmp_db)
    page.check_against_dictionary()
    # Reject the first suggestion: text unchanged, one left.
    page.dict_list.setCurrentRow(0)
    page._reject_selected_suggestion()
    assert page.dict_list.count() == 1
    assert "teh cat sat" in page.transcript_text()
    # Accept the remaining one: only that segment changes.
    page.dict_list.setCurrentRow(0)
    page._accept_selected_suggestion()
    assert page.dict_list.count() == 0
    assert "teh cat sat" in page.transcript_text()
    assert "the dog ran" in page.transcript_text()
    # Restore the original ASR text.
    assert page.restore_original_transcript() is True
    assert "teh cat sat" in page.transcript_text()
    assert "teh dog ran" in page.transcript_text()
    # And it persisted to the database.
    row = tmp_db.get_transcription_project(project.id)
    assert "teh cat sat" in row["transcript"]


def test_transcription_reject_all_changes_nothing(window, tmp_db):
    _seed_dictionary(tmp_db)
    page, project = _transcription_page_with_segments(window, tmp_db)
    page.check_against_dictionary()
    page._reject_all_suggestions()
    assert page.dict_list.count() == 0
    assert "teh cat sat" in page.transcript_text()
    assert "teh dog ran" in page.transcript_text()


def test_transcription_accept_all(window, tmp_db):
    _seed_dictionary(tmp_db)
    page, project = _transcription_page_with_segments(window, tmp_db)
    page.check_against_dictionary()
    page._accept_all_suggestions()
    assert page.dict_list.count() == 0
    assert "the cat sat" in page.transcript_text()
    assert "the dog ran" in page.transcript_text()
    assert page.restore_original_transcript() is True
    assert "teh cat sat" in page.transcript_text()


def test_transcription_check_with_no_rules(window, tmp_db):
    page, _ = _transcription_page_with_segments(window, tmp_db)
    assert page.check_against_dictionary() == []
    assert "No correction rules" in page.dict_status_label.text()


def test_transcription_restore_without_check_fails(window, tmp_db):
    page, _ = _transcription_page_with_segments(window, tmp_db)
    assert page.restore_original_transcript() is False


# -- script writer ---------------------------------------------------------------

def _script_writer(window):
    window.navigate("script_writer")
    page = window.pages["script_writer"]
    page.editor_page.confirm_handler = lambda title, text: True
    page.editor_page.new_document()
    return page


def _set_script_text(page, text):
    page.editor_page.editor.setPlainText(text)
    page.editor_page.update_counts()


def test_script_writer_is_real_page(window):
    from ui.script_writer import ScriptWriterPage
    window.navigate("script_writer")
    page = window.pages["script_writer"]
    assert isinstance(page, ScriptWriterPage)
    assert page.editor_page is not None
    assert page.goal_spin.value() == 500


def test_script_goal_progress(window):
    page = _script_writer(window)
    _set_script_text(page, "one two three four five")
    page.goal_spin.setValue(10)
    page.editor_page.update_counts()
    assert page.progress_bar.value() == 50
    assert "5 / 10 words (50%)" in page.progress_label.text()
    _set_script_text(page, "one two three four five six seven eight nine ten")
    page.editor_page.update_counts()
    assert page.progress_bar.value() == 100
    assert "10 / 10 words (100%)" in page.progress_label.text()


def test_script_paragraph_move_up_down(window):
    page = _script_writer(window)
    _set_script_text(page, "Para one\n\nPara two\n\nPara three")
    editor = page.editor_page.editor
    cursor = editor.textCursor()
    cursor.setPosition(12)  # inside "Para two"
    editor.setTextCursor(cursor)
    assert page.move_paragraph(-1) is True
    assert editor.toPlainText() == "Para two\n\nPara one\n\nPara three"
    assert page.move_paragraph(1) is True
    assert editor.toPlainText() == "Para one\n\nPara two\n\nPara three"
    # First paragraph cannot move up; last cannot move down.
    cursor.setPosition(2)
    editor.setTextCursor(cursor)
    assert page.move_paragraph(-1) is False
    cursor.setPosition(len(editor.toPlainText()) - 2)
    editor.setTextCursor(cursor)
    assert page.move_paragraph(1) is False
    assert editor.toPlainText() == "Para one\n\nPara two\n\nPara three"


def test_script_paragraph_split(window):
    page = _script_writer(window)
    _set_script_text(page, "Para one two")
    editor = page.editor_page.editor
    cursor = editor.textCursor()
    cursor.setPosition(8)  # between "one" and "two"
    editor.setTextCursor(cursor)
    assert page.split_paragraph() is True
    assert editor.toPlainText() == "Para one\n\n two"
    _, _, paras = page.editor_page.update_counts()
    assert paras == 2
    editor.undo()
    assert editor.toPlainText() == "Para one two"


def test_script_save_and_recovery(window, tmp_db):
    page = _script_writer(window)
    page.editor_page.title_edit.setText("My Script")
    _set_script_text(page, "Hello script world")
    doc_id = page.save_script()
    assert doc_id is not None
    saved = tmp_db.get_document(doc_id)
    assert saved["workspace"] == "script"
    assert saved["content"] == "Hello script world"
    # Recovery: a fresh blank script reopens the saved one.
    page.editor_page.confirm_handler = lambda title, text: True
    page.new_script()
    assert page.editor_page.editor.toPlainText() == ""
    assert page.open_script(doc_id) is True
    assert page.editor_page.editor.toPlainText() == "Hello script world"
    assert page.editor_page.title_edit.text() == "My Script"
    # The saved script shows in the Scripts list.
    page.refresh()
    assert page.scripts_list.count() == 1


def test_script_autosave_creates_script_document(window, tmp_db):
    page = _script_writer(window)
    _set_script_text(page, "autosaved script draft")
    doc_id = page.editor_page.autosave_now()
    assert doc_id is not None
    assert tmp_db.get_document(doc_id)["workspace"] == "script"
    page.refresh()
    assert page.scripts_list.count() == 1


def test_script_export_txt_and_docx(window, tmp_path):
    page = _script_writer(window)
    _set_script_text(page, "Line one\nLine two")
    txt = page.editor_page.export_txt(tmp_path / "script.txt")
    assert txt.read_text(encoding="utf-8") == "Line one\nLine two"
    docx_path = page.editor_page.export_docx(tmp_path / "script.docx")
    from docx import Document
    doc = Document(str(docx_path))
    assert [p.text for p in doc.paragraphs] == ["Line one", "Line two"]


def test_script_voice_insert_routing(window):
    """The Script Writer's voice button routes the voice result here,
    not into Quick Typing."""
    page = _script_writer(window)
    _set_script_text(page, "intro ")
    page.voice_btn.click()
    assert window.current_page_id() == "voice_typing"
    window.insert_voice_text("ሰላም")
    assert window.current_page_id() == "script_writer"
    assert "ሰላም" in page.editor_page.editor.toPlainText()
    # The next voice insert goes back to Quick Typing (one-shot target).
    window.insert_voice_text("after")
    assert window.current_page_id() == "quick_typing"


def test_script_find_bar_and_focus(window):
    page = _script_writer(window)
    assert page.editor_page.find_bar.isVisible() is False
    page.find_btn.click()
    assert page.editor_page.find_bar.isVisible() is True
    page.focus_btn.setChecked(True)
    assert window.sidebar_widget.isHidden()
    page.focus_btn.setChecked(False)
    assert not window.sidebar_widget.isHidden()
