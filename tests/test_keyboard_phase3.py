"""Phase 3 keyboard tests: phonetic composition engine.

Covers every consonant family x all 8 orders (generated from the layout
JSON itself, so the tests verify the data the engine loads), digraphs,
apostrophes, punctuation (Ethiopic + Western), numbers (Ethiopic +
Western), capitals, backspace step-by-step, longest-match, commit
boundaries, layout switching, JSON editability, and the keyboard page.
"""

import json
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from engine.keyboard.engine import KeyboardEngine

LAYOUT_JSON = Path(__file__).resolve().parent.parent / \
    "keyboard_layouts" / "amharic" / "phonetic.json"


def load_layout():
    return json.loads(LAYOUT_JSON.read_text(encoding="utf-8"))


def type_seq(engine, seq):
    """Type a keystroke sequence; capitals are Shift + lowercase key."""
    for ch in seq:
        if ch.isupper():
            engine.press_key("Shift")
            engine.press_key(ch.lower())
        else:
            engine.press_key(ch)


def am_engine():
    return KeyboardEngine(layout="amharic_phonetic")


def flush_seq(seq, layout="amharic_phonetic"):
    """Type seq into a fresh engine and flush everything; return text."""
    engine = KeyboardEngine(layout=layout)
    type_seq(engine, seq)
    return engine.flush()


def commit_seq(seq, layout="amharic_phonetic"):
    """Type seq and call commit() once (no boundary); return text."""
    engine = KeyboardEngine(layout=layout)
    type_seq(engine, seq)
    return engine.commit()


# -- L family (mandatory, all 8 orders, explicit) -----------------------
@pytest.mark.parametrize("seq,expected", [
    ("le", "\u1208"), ("lu", "\u1209"), ("li", "\u120a"),
    ("la", "\u120b"), ("lie", "\u120c"), ("l", "\u120d"),
    ("lo", "\u120e"), ("lua", "\u120f"),
])
def test_l_family_all_orders(seq, expected):
    assert flush_seq(seq) == expected


def test_l_family_longest_match():
    # "li" must not become ሊ+e: it waits because "lie" is longer.
    engine = am_engine()
    type_seq(engine, "li")
    assert engine.commit() == ""          # still pending
    assert engine.pending_raw == "li"
    assert engine.pending_text == "\u120a"
    type_seq(engine, "e")
    assert engine.commit() == "\u120c"    # lie -> ሌ


# -- every family x every order (generated from the JSON) ---------------
def _family_cases():
    layout = load_layout()
    cases = []
    for fam in layout["families"]:
        key = fam["key"]
        for suffix, fidel in fam["orders"].items():
            seq = key if suffix == "bare" else key + suffix
            cases.append((seq, fidel))
        for lab_key, fidel in fam.get("labialized", {}).items():
            # Both spellings: qwe (w) and que (u) reach the same fidel.
            cases.append((key + lab_key, fidel))
            u_spelling = {"we": "ue", "wu": "uu", "wi": "ui",
                          "wa": "ua", "wie": "uie"}[lab_key]
            cases.append((key + u_spelling, fidel))
        if "ua" in fam["orders"]:
            cases.append((key + "wa", fam["orders"]["ua"]))
    for alias, target in layout["aliases"].items():
        fam = next(f for f in layout["families"] if f["key"] == target)
        for suffix, fidel in fam["orders"].items():
            seq = alias if suffix == "bare" else alias + suffix
            cases.append((seq, fidel))
    for lower, upper in layout["capital_aliases"].items():
        fam = next(f for f in layout["families"] if f["key"] == lower)
        for suffix, fidel in fam["orders"].items():
            seq = upper if suffix == "bare" else upper + suffix
            cases.append((seq, fidel))
    return cases


@pytest.mark.parametrize("seq,expected", _family_cases())
def test_every_family_every_order(seq, expected):
    assert flush_seq(seq) == expected, seq


def test_capital_families_are_distinct():
    # GFF, not the task brief's examples: S is ጸ (ሠ is "ss"),
    # K is ኸ (ቀ is q/Q), X is ሸ (ኀ is "hh").
    assert flush_seq("Se") == "\u1338"   # S + e -> ጸ
    assert flush_seq("sse") == "\u1220"  # ss + e -> ሠ
    assert flush_seq("Ke") == "\u12b8"   # K + e -> ኸ
    assert flush_seq("qe") == "\u1240"   # q + e -> ቀ
    assert flush_seq("xe") == "\u1238"   # x + e -> ሸ
    assert flush_seq("hhe") == "\u1280"  # hh + e -> ኀ
    assert flush_seq("He") == "\u1210"   # H + e -> ሐ
    assert flush_seq("Te") == "\u1320"   # T + e -> ጠ
    assert flush_seq("Ce") == "\u1328"   # C + e -> ጨ
    assert flush_seq("Ne") == "\u1298"   # N + e -> ኘ
    assert flush_seq("Pe") == "\u1330"   # P + e -> ጰ
    assert flush_seq("Ze") == "\u12e0"   # Z + e -> ዠ


# -- standalone vowels ----------------------------------------------------
@pytest.mark.parametrize("seq,expected", [
    ("a", "\u12a0"), ("u", "\u12a1"), ("i", "\u12a2"),
    ("e", "\u12a5"), ("o", "\u12a6"), ("ie", "\u12a4"),
    ("aa", "\u12d3"), ("aaa", "\u12d0"), ("aaaa", "\u12a3"),
    ("ee", "\u12d5"), ("ii", "\u12d2"), ("uu", "\u12d1"),
    ("oo", "\u12d6"), ("iie", "\u12d4"), ("ua", "\u12a7"),
])
def test_standalone_vowels(seq, expected):
    assert flush_seq(seq) == expected


def test_capital_e_is_fifth_order_glottal():
    engine = am_engine()
    engine.press_key("Shift")
    engine.press_key("e")
    assert engine.flush() == "\u12a4"  # E -> ኤ (SERA convention)


def test_backtick_pharyngeal_family():
    assert flush_seq("`e") == "\u12d0"  # `e -> ዐ
    assert flush_seq("`u") == "\u12d1"
    assert flush_seq("`a") == "\u12d3"
    assert flush_seq("`ie") == "\u12d4"
    assert flush_seq("`") == "\u12d5"   # bare ` -> ዕ
    assert flush_seq("`o") == "\u12d6"


# -- digraphs ---------------------------------------------------------------
@pytest.mark.parametrize("seq,expected", [
    ("she", "\u1238"), ("shu", "\u1239"), ("shi", "\u123a"),
    ("sha", "\u123b"), ("shie", "\u123c"), ("sh", "\u123d"),
    ("sho", "\u123e"), ("shua", "\u123f"),
    ("che", "\u1278"), ("ch", "\u127d"),
    ("nye", "\u1298"), ("ny", "\u129d"), ("gne", "\u1298"),
    ("zhe", "\u12e0"), ("zh", "\u12e5"),
    ("tse", "\u1338"), ("ts", "\u133d"),
    ("tze", "\u1340"), ("tz", "\u1345"),
    ("phe", "\u1330"), ("ph", "\u1335"),
    ("sze", "\u1220"), ("sz", "\u1225"),
    ("khe", "\u12b8"), ("kh", "\u12bd"),
    ("the", "\u1320"), ("th", "\u1325"),
])
def test_digraphs(seq, expected):
    assert flush_seq(seq) == expected


def test_digraphs_not_implemented():
    # "tch" and "dz" could not be verified against GFF or the other
    # sources, so they are NOT digraphs: they split at the longest match.
    assert flush_seq("tch") == "\u1275\u127d"  # t + ch -> ትች
    assert flush_seq("dz") == "\u12f5\u12dd"   # d + z -> ድዝ


# -- apostrophe ---------------------------------------------------------------
def test_apostrophe_separates():
    assert flush_seq("l'e") == "\u120d\u12a5"      # l'e -> ልእ
    assert flush_seq("mel'ak") == "\u1218\u120d\u12a0\u12ad"  # መልአክ
    assert flush_seq("m'eeraf") == "\u121d\u12d5\u122b\u134d"  # ምዕራፍ


def test_double_apostrophe_is_literal():
    assert flush_seq("k''") == "\u12ad'"          # k'' -> ክ'
    assert flush_seq("mel''ak") == "\u1218\u120d'\u12a0\u12ad"


def test_lone_trailing_apostrophe_is_consumed():
    # A single ' is a separator, not a character: "l' " -> ል + space.
    engine = am_engine()
    type_seq(engine, "l' ")
    assert engine.commit() == "\u120d "


# -- punctuation ---------------------------------------------------------------
@pytest.mark.parametrize("seq,expected", [
    (":", "\u1361"), ("::", "\u1362"), (",", "\u1363"),
    (",,", "\u1365"), (";", "\u1364"), (";;", ";"),
    (":-", "\u1366"), (":+", "\u1360"), (":#", "\u1368"),
    ("??", "\u1367"), ("<", "\u2039"), (">", "\u203a"),
    ("<<", "\u00ab"), (">>", "\u00bb"),
])
def test_ethiopic_punctuation(seq, expected):
    assert flush_seq(seq) == expected


def test_western_punctuation_passthrough():
    assert flush_seq(".") == "."
    assert flush_seq("!") == "!"
    assert flush_seq("?") == "?"       # single ? stays Western
    assert flush_seq("...") == "..."
    engine = am_engine()
    type_seq(engine, "selam.")
    assert engine.flush() == "\u1230\u120b\u121d."


def test_triple_colon_is_not_an_escape():
    # "::" is already a mapping, so ":::" composes as ። + ፡.
    assert flush_seq(":::") == "\u1362\u1361"


# -- numbers -------------------------------------------------------------------
@pytest.mark.parametrize("seq,expected", [
    ("#1", "\u1369"), ("#2", "\u136a"), ("#9", "\u1371"),
    ("#10", "\u1372"), ("#20", "\u1373"), ("#90", "\u137a"),
    ("#12", "\u1372\u136a"), ("#25", "\u1373\u136d"),
    ("#100", "\u137b"), ("#1000", "\u1372\u137b"),
    ("#10000", "\u137c"), ("#2026", "\u1373\u137b\u1373\u136e"),
    ("#0", "0"),  # no Ethiopic zero: passes through
])
def test_ethiopic_numbers(seq, expected):
    assert flush_seq(seq) == expected


def test_western_digits_passthrough():
    assert flush_seq("123") == "123"
    assert flush_seq("2026") == "2026"


def test_number_escape():
    assert flush_seq("##1") == "#1"
    assert flush_seq("##") == "#"


def test_number_pending_and_backspace():
    engine = am_engine()
    type_seq(engine, "#12")
    assert engine.pending_raw == "#12"
    assert engine.pending_text == "\u1372\u136a"
    assert engine.commit() == ""          # numbers wait for more digits
    assert engine.backspace() is True
    assert engine.pending_raw == "#1"
    assert engine.flush() == "\u1369"


# -- capitals / shift / caps ---------------------------------------------------
def test_shift_gives_capital_family():
    engine = am_engine()
    engine.press_key("Shift")
    engine.press_key("s")
    engine.press_key("e")
    assert engine.commit() == "\u1338"    # Se -> ጸ
    # Shift is one-shot: the next letter is lowercase again.
    engine.press_key("e")
    assert engine.flush() == "\u12a5"     # e -> እ


def test_caps_lock_latches_in_amharic():
    engine = am_engine()
    engine.press_key("CapsLock")
    engine.press_key("t")
    engine.press_key("e")
    assert engine.commit() == "\u1320"    # Te -> ጠ
    engine.press_key("CapsLock")
    engine.press_key("t")
    engine.press_key("e")
    assert engine.commit() == "\u1270"    # te -> ተ


def test_shift_with_english_layout_is_plain_latin():
    engine = KeyboardEngine(layout="english")
    engine.press_key("Shift")
    engine.press_key("s")
    assert engine.commit() == "S"
    engine.press_key("Shift")
    engine.press_key("1")
    assert engine.commit() == "!"


# -- backspace -------------------------------------------------------------------
def test_backspace_steps_through_pending():
    engine = am_engine()
    type_seq(engine, "lie")
    assert engine.pending_raw == "lie"
    assert engine.backspace() is True
    assert engine.pending_raw == "li"
    assert engine.pending_text == "\u120a"
    assert engine.backspace() is True
    assert engine.pending_raw == "l"
    assert engine.backspace() is True
    assert engine.pending_raw == ""
    assert engine.backspace() is False  # nothing left: editor deletes


def test_backspace_restores_flushed_syllable():
    # Type selam with no commit: ሰላ is flushed, m is pending.
    engine = am_engine()
    type_seq(engine, "selam")
    assert engine.backspace() is True   # pending "m" -> ""
    assert engine.backspace() is True   # flushed ላ back to pending "la"
    assert engine.pending_raw == "la"
    assert engine.backspace() is True
    assert engine.pending_raw == "l"
    assert engine.backspace() is True
    assert engine.pending_raw == ""
    assert engine.backspace() is True   # flushed ሰ back to pending "se"
    assert engine.pending_raw == "se"
    assert engine.backspace() is True
    assert engine.pending_raw == "s"
    assert engine.backspace() is True
    assert engine.pending_raw == ""
    assert engine.backspace() is False


def test_backspace_on_punctuation_and_empty():
    engine = am_engine()
    assert engine.backspace() is False
    type_seq(engine, "::")
    assert engine.backspace() is True
    assert engine.pending_raw == ":"
    assert engine.backspace() is True
    assert engine.pending_raw == ""
    assert engine.backspace() is False


# -- longest match / commit boundaries --------------------------------------------
def test_commit_returns_only_final_syllables():
    engine = am_engine()
    type_seq(engine, "selam")
    assert engine.commit() == "\u1230\u120b"  # ሰላ ready; m waits
    assert engine.pending_raw == "m"
    assert engine.flush() == "\u121d"


def test_space_boundary_flushes_pending():
    engine = am_engine()
    type_seq(engine, "selam ")
    assert engine.commit() == "\u1230\u120b\u121d "


def test_enter_tab_escape_boundaries():
    for boundary, char in (("Enter", "\n"), ("Tab", "\t"),
                           ("Escape", "")):
        engine = am_engine()
        type_seq(engine, "l")
        engine.press_key(boundary)
        assert engine.commit() == "\u120d" + char, boundary


def test_punctuation_boundary_flushes_pending():
    engine = am_engine()
    type_seq(engine, "l")
    engine.press_key(":")
    engine.press_key(":")
    assert engine.commit() == "\u120d\u1362"  # ል + ።


def test_ambiguous_sh_waits_for_vowel():
    engine = am_engine()
    type_seq(engine, "sh")
    assert engine.commit() == ""          # "sh" could become "she"
    assert engine.pending_text == "\u123d"
    type_seq(engine, "e")
    assert engine.commit() == "\u1238"    # she -> ሸ


def test_invalid_sequence_splits_at_longest_match():
    # "qw" has no fidel; the next key forces q -> ቅ, then w starts over.
    assert flush_seq("qwx") == "\u1245\u12cd\u123d"  # qw -> ቅው + x -> ሽ


# -- layout switching / JSON ---------------------------------------------------------
def test_layout_switching_and_passthrough():
    engine = KeyboardEngine(layout="amharic_phonetic")
    type_seq(engine, "le")
    engine.set_layout("english")
    assert engine.pending_raw == ""      # switch drops pending
    type_seq(engine, "le")
    assert engine.commit() == "le"       # English: plain Latin
    engine.set_layout("amharic_phonetic")
    type_seq(engine, "le")
    assert engine.commit() == "\u1208"


def test_unknown_layout_raises():
    engine = am_engine()
    with pytest.raises(ValueError):
        engine.set_layout("klingon")


def test_engine_loads_json_not_fallback():
    engine = am_engine()
    assert engine.used_fallback_layout is False
    assert engine.layout_path == LAYOUT_JSON


def test_edited_json_changes_engine(tmp_path):
    layout = load_layout()
    layout["standalone_vowels"]["a"] = "X"
    edited = tmp_path / "phonetic.json"
    edited.write_text(json.dumps(layout, ensure_ascii=False),
                      encoding="utf-8")
    engine = KeyboardEngine(layout="amharic_phonetic", layout_path=edited)
    assert engine.used_fallback_layout is False
    engine.press_key("a")
    assert engine.flush() == "X"


def test_missing_json_falls_back():
    engine = KeyboardEngine(layout="amharic_phonetic",
                            layout_path="/nonexistent/phonetic.json")
    assert engine.used_fallback_layout is True
    type_seq(engine, "le")
    assert engine.commit() == "\u1208"


def test_display_labels_come_from_layout():
    engine = am_engine()
    assert engine.display_label("h") == "\u1205"   # bare h -> ህ
    assert engine.display_label("l") == "\u120d"
    assert engine.display_label("s") == "\u1235"
    assert engine.display_label("a") == "\u12a0"
    engine.press_key("Shift")
    assert engine.display_label("s") == "\u133d"   # Shift shows ጽ family


# -- keyboard page (window fixture) --------------------------------------------
def _click_key(keyboard, key_id):
    btn = keyboard.key_buttons[key_id][0]
    QTest.mouseClick(btn, Qt.LeftButton)


def test_keyboard_page_is_real_not_placeholder(window):
    window.navigate("keyboard")
    page = window.pages["keyboard"]
    assert window.current_page_id() == "keyboard"
    assert page.test_edit is not None
    assert page.keyboard is not None
    assert page.ref_table.rowCount() == len(load_layout()["families"])
    assert page.ref_table.columnCount() == 9


def test_keyboard_page_test_area_typing(window):
    window.navigate("keyboard")
    page = window.pages["keyboard"]
    page.layout_combo.setCurrentIndex(
        page.layout_combo.findData("amharic_phonetic"))
    _click_key(page.keyboard, "h")
    assert page.test_edit.toPlainText() == ""
    assert "h" in page.pending_label.text()
    _click_key(page.keyboard, "e")
    assert page.test_edit.toPlainText() == "\u1200"  # he -> ሀ
    assert page.pending_label.text() == "Pending: —"
    # Pending "l" flushed by the Commit button.
    _click_key(page.keyboard, "l")
    assert page.test_edit.toPlainText() == "\u1200"
    QTest.mouseClick(page.commit_btn, Qt.LeftButton)
    assert page.test_edit.toPlainText() == "\u1200\u120d"


def test_keyboard_page_layout_selector_syncs_editor(window):
    window.navigate("keyboard")
    page = window.pages["keyboard"]
    page.layout_combo.setCurrentIndex(
        page.layout_combo.findData("english"))
    editor = window.pages["quick_typing"]
    assert editor.keyboard.engine.layout == "english"
    page.layout_combo.setCurrentIndex(
        page.layout_combo.findData("amharic_phonetic"))
    assert editor.keyboard.engine.layout == "amharic_phonetic"


def test_editor_pending_backspace_then_delete(window):
    window.navigate("quick_typing")
    editor = window.pages["quick_typing"]
    editor.keyboard.set_layout("amharic_phonetic")
    _click_key(editor.keyboard, "l")
    _click_key(editor.keyboard, "i")
    # Pending "li": backspace steps the composition, deletes nothing.
    _click_key(editor.keyboard, "Backspace")
    assert editor.editor.toPlainText() == ""
    assert editor.keyboard.pending_label.text() == "Pending: \u120d  (l)"
    _click_key(editor.keyboard, "Backspace")
    assert editor.keyboard.pending_label.text() == ""
    # Nothing pending now: backspace deletes editor text (none here,
    # so still empty — and no crash).
    _click_key(editor.keyboard, "Backspace")
    assert editor.editor.toPlainText() == ""
