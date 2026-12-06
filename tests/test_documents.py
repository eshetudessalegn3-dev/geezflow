"""Phase 2 document tests: CRUD, search, delete confirmation, and the
dashboard recents opening their document in the editor."""

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest


def test_document_update_rename_search(tmp_db):
    doc_id = tmp_db.create_document("Shopping list", content="buy injera")
    other = tmp_db.create_document("Diary", content="today was quiet")
    assert tmp_db.update_document(doc_id, content="buy injera and coffee")
    assert tmp_db.get_document(doc_id)["content"] == "buy injera and coffee"
    assert tmp_db.rename_document(doc_id, "Shopping")
    assert tmp_db.get_document(doc_id)["title"] == "Shopping"
    assert tmp_db.update_document(9999, title="nope") is False
    assert tmp_db.rename_document(9999, "nope") is False

    found = tmp_db.search_documents("injera")
    assert [d["id"] for d in found] == [doc_id]
    found = tmp_db.search_documents("diary")
    assert [d["id"] for d in found] == [other]
    assert len(tmp_db.search_documents("")) == 2
    assert tmp_db.search_documents("zzzz") == []


def test_documents_page_lists_and_searches(window, tmp_db):
    tmp_db.create_document("Alpha Doc", content="first")
    tmp_db.create_document("Beta Doc", content="second")
    window.navigate("documents")
    page = window.pages["documents"]
    assert page.list_widget.count() == 2
    page.search_edit.setText("alpha")
    assert page.list_widget.count() == 1
    page.search_edit.setText("zzz-no-match")
    assert page.list_widget.count() == 0
    assert page.empty_label.isVisible()
    page.search_edit.setText("")
    assert page.list_widget.count() == 2


def test_documents_page_delete_confirmation(window, tmp_db):
    doc_id = tmp_db.create_document("Delete Me", content="x")
    window.navigate("documents")
    page = window.pages["documents"]
    assert page.list_widget.count() == 1

    # User says No: the document stays.
    page.confirm_handler = lambda title, text: False
    assert page.delete_document(doc_id) is False
    assert tmp_db.get_document(doc_id) is not None

    # User says Yes: the document is gone.
    page.confirm_handler = lambda title, text: True
    assert page.delete_document(doc_id) is True
    assert tmp_db.get_document(doc_id) is None
    assert page.list_widget.count() == 0
    assert page.delete_document(doc_id) is False  # already gone


def test_documents_page_rename(window, tmp_db):
    doc_id = tmp_db.create_document("Old Name", content="x")
    window.navigate("documents")
    page = window.pages["documents"]
    assert page.rename_document(doc_id, "New Name") is True
    assert tmp_db.get_document(doc_id)["title"] == "New Name"
    assert page.rename_document(doc_id, "   ") is False
    assert tmp_db.get_document(doc_id)["title"] == "New Name"


def test_documents_page_open_loads_editor(window, tmp_db):
    doc_id = tmp_db.create_document("Open Me", content="editor content here")
    window.navigate("documents")
    page = window.pages["documents"]
    assert page.open_document(doc_id) is True
    assert window.current_page_id() == "quick_typing"
    editor = window.pages["quick_typing"]
    assert editor.doc_id == doc_id
    assert editor.editor.toPlainText() == "editor content here"
    assert page.open_document(9999) is False


def test_dashboard_recent_click_opens_document(window, tmp_db):
    doc_id = tmp_db.create_document("Recent Doc", content="recent content")
    window.navigate("home")
    dashboard = window.pages["home"]
    dashboard.refresh()
    assert dashboard.docs_list.count() == 1
    item = dashboard.docs_list.item(0)
    rect = dashboard.docs_list.visualItemRect(item)
    QTest.mouseClick(dashboard.docs_list.viewport(), Qt.LeftButton,
                     pos=rect.center())
    assert window.current_page_id() == "quick_typing"
    editor = window.pages["quick_typing"]
    assert editor.doc_id == doc_id
    assert editor.editor.toPlainText() == "recent content"
