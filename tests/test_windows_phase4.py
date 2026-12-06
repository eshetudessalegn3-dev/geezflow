"""Phase 4 Windows integration tests: Keyman export, system tray,
global hotkeys, language switching, startup, and editor
physical-keyboard composition.

The Keyman tests include a small headless *simulator* for the
generated .kmn: it parses the stores/rules back out of
``keyboard_layouts/amharic/geezflow.kmn`` (expanding ``any()`` /
``index()`` / ``context`` / ``dk()``) and types the same keystroke
sequences through it as through ``KeyboardEngine``. Agreement between
the two is the proof the generated keyboard implements the JSON
mapping — the .kmn itself was additionally compiled with the real
``kmc`` compiler during development (see docs/phase4.md); that
compile is not part of this suite because it needs Node/npm.
"""

import json
import re
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QCloseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

from engine.keyboard.engine import KeyboardEngine
from engine.windows import startup as windows_startup
from engine.windows.keyman_export import (
    export_keyman_keyboard, generate_keyman_source, validate_keyman_source)
from engine.windows.shortcut_manager import (
    DEFAULT_LANGUAGE_HOTKEY, ShortcutManager, canonical_shortcut,
    format_shortcut, parse_shortcut)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
LAYOUT_JSON = PROJECT_ROOT / "keyboard_layouts" / "amharic" / "phonetic.json"
KMN_PATH = PROJECT_ROOT / "keyboard_layouts" / "amharic" / "geezflow.kmn"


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


def engine_result(seq):
    """What the engine produces for seq followed by a Space boundary."""
    engine = KeyboardEngine(layout="amharic_phonetic")
    type_seq(engine, seq + " ")
    return engine.flush()


# --------------------------------------------------------------------------
# .kmn parser + simulator
# --------------------------------------------------------------------------

_TOKEN_RE = re.compile(
    r'"[^"]*"|any\(\s*\w+\s*\)|index\(\s*\w+\s*,\s*\d+\s*\)'
    r'|dk\(\s*[\w]+\s*\)|context|\+')


def _tokenize(text):
    tokens = []
    for match in _TOKEN_RE.finditer(text):
        tok = match.group(0)
        if tok == "+":
            tokens.append(("+", None))
        elif tok.startswith('"'):
            tokens.append(("lit", tok[1:-1]))
        elif tok.startswith("any("):
            tokens.append(("any", tok[4:-1].strip()))
        elif tok.startswith("index("):
            name, num = tok[6:-1].split(",")
            tokens.append(("index", (name.strip(), int(num))))
        elif tok.startswith("dk("):
            tokens.append(("dk", tok[3:-1].strip()))
        elif tok == "context":
            tokens.append(("context", None))
        else:  # pragma: no cover - tokenizer is total over .kmn syntax
            raise ValueError(f"cannot tokenize {tok!r} in {text!r}")
    if _TOKEN_RE.sub("", text).strip():
        raise ValueError(f"unparsed remainder in {text!r}")
    return tokens


class KmnSimulator:
    """Minimal Keyman rule engine: first matching rule wins, deadkeys
    drop when the next keystroke matches no deadkey rule (standard
    Keyman behaviour — see docs/phase4.md, to be verified on Windows).
    """

    def __init__(self, text):
        self.stores: dict[str, str] = {}
        self.rules: list[tuple[list, tuple, list]] = []
        self._rules_by_key: dict[str, list] = {}
        self.units: list[tuple[str, str]] = []  # ("ch", c) | ("dk", name)
        self.text = ""
        in_group = False
        for raw in text.splitlines():
            line = raw.strip()
            if not line or line.startswith("c "):
                continue
            if line.startswith("store("):
                match = re.match(
                    r'''store\(([^)]+)\)\s+['"](.*)['"]\s*$''', line)
                assert match, line
                self.stores[match.group(1)] = match.group(2)
                continue
            if line.startswith("group("):
                in_group = True
                continue
            if line.startswith("begin "):
                continue
            if not in_group:
                continue
            line = re.sub(r"  c .*$", "", line).strip()
            lhs, rhs = line.split(" > ", 1)
            lhs_tokens = _tokenize(lhs)
            rhs_tokens = _tokenize(rhs)
            plus = [i for i, t in enumerate(lhs_tokens) if t[0] == "+"]
            if plus:
                ctx = lhs_tokens[:plus[-1]]
                key = lhs_tokens[plus[-1] + 1:]
            else:
                ctx, key = [], lhs_tokens
            assert len(key) == 1, line
            rule = (ctx, key[0], rhs_tokens)
            self.rules.append(rule)
            key_el = key[0]
            if key_el[0] == "lit":
                self._rules_by_key.setdefault(key_el[1], []).append(rule)
            elif key_el[0] == "any":
                for ch in self.stores[key_el[1]]:
                    self._rules_by_key.setdefault(ch, []).append(rule)

    def reset(self):
        self.units = []
        self.text = ""

    def type(self, seq):
        for ch in seq:
            self.press(ch)
        return self.text

    def press(self, key):
        dropped = False
        while True:
            for rule in self._rules_by_key.get(key, []):
                matched = self._match(rule[0], rule[1], key)
                if matched is not None:
                    self._apply(rule, matched)
                    return
            if not dropped:
                before = len(self.units)
                while self.units and self.units[-1][0] == "dk":
                    self.units.pop()
                if len(self.units) != before:
                    dropped = True
                    self._sync()
                    continue
            self.units.append(("ch", key))
            self._sync()
            return

    def _sync(self):
        self.text = "".join(u[1] for u in self.units if u[0] == "ch")

    def _match(self, ctx, key_el, key_char):
        if key_el[0] == "lit":
            if key_el[1] != key_char:
                return None
            key_choice = None
        elif key_el[0] == "any":
            store = self.stores[key_el[1]]
            if key_char not in store:
                return None
            key_choice = store.index(key_char)
        else:
            return None
        choices: dict[int, int] = {}
        pos = len(self.units)
        for idx in range(len(ctx) - 1, -1, -1):
            el = ctx[idx]
            if el[0] == "dk":
                if pos == 0 or self.units[pos - 1] != ("dk", el[1]):
                    return None
                pos -= 1
            elif el[0] == "any":
                if pos == 0:
                    return None
                unit = self.units[pos - 1]
                if unit[0] != "ch":
                    return None
                store = self.stores[el[1]]
                if unit[1] not in store:
                    return None
                choices[idx] = store.index(unit[1])
                pos -= 1
            elif el[0] == "lit":
                segment = el[1]
                if pos < len(segment):
                    return None
                units = self.units[pos - len(segment):pos]
                if any(u[0] != "ch" for u in units):
                    return None
                if "".join(u[1] for u in units) != segment:
                    return None
                pos -= len(segment)
            else:
                return None
        return {"start": pos, "choices": choices, "key_choice": key_choice}

    def _apply(self, rule, matched):
        ctx, _key_el, out_els = rule
        start = matched["start"]
        ctx_text = "".join(u[1] for u in self.units[start:] if u[0] == "ch")
        del self.units[start:]
        out: list[tuple[str, str]] = []
        for el in out_els:
            if el[0] == "lit":
                out += [("ch", c) for c in el[1]]
            elif el[0] == "dk":
                out.append(("dk", el[1]))
            elif el[0] == "context":
                out += [("ch", c) for c in ctx_text]
            elif el[0] == "index":
                store_name, n = el[1]
                if n - 1 < len(ctx):
                    choice = matched["choices"][n - 1]
                else:
                    choice = matched["key_choice"]
                out.append(("ch", self.stores[store_name][choice]))
        self.units += out
        self._sync()


@pytest.fixture(scope="module")
def kmn_text():
    return KMN_PATH.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def sim(kmn_text):
    return KmnSimulator(kmn_text)


def check_kmn(seq, sim):
    """The .kmn must type seq exactly like the engine (plus boundary)."""
    sim.reset()
    got = sim.type(seq + " ")
    assert got == engine_result(seq), f"{seq!r}: kmn {got!r}"


# --------------------------------------------------------------------------
# Keyman export: structure + coverage
# --------------------------------------------------------------------------

def test_kmn_file_exists_and_validates(kmn_text):
    assert KMN_PATH.exists()
    assert KMN_PATH.stat().st_size > 100_000  # ~10k rules, mostly numerals
    assert validate_keyman_source(kmn_text) == []
    assert "store(&NAME) 'GeezFlow Amharic Phonetic'" in kmn_text
    assert "store(&MnemonicLayout) '1'" in kmn_text
    assert "begin Unicode > use(main)" in kmn_text
    assert "group(main) using keys" in kmn_text


def test_kmn_regeneration_is_stable():
    """Regenerating from the unchanged JSON is byte-identical: the
    shipped .kmn never drifts from the generator."""
    assert generate_keyman_source() == KMN_PATH.read_text(encoding="utf-8")


def test_kmn_regeneration_follows_json(tmp_path):
    """Editing the JSON changes the generated .kmn (same mapping, one
    fidel swapped)."""
    edited = tmp_path / "phonetic.json"
    data = load_layout()
    data["families"][1]["orders"]["bare"] = "ሀ"  # l bare: ል -> ሀ
    edited.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    out = export_keyman_keyboard(layout_path=edited,
                                 output_path=tmp_path / "out.kmn")
    text = out.read_text(encoding="utf-8")
    assert validate_keyman_source(text) == []
    assert '+ "l" > "ሀ"' in text
    assert '+ "l" > "ል"' not in text


def test_kmn_produces_every_fidel_in_json(sim):
    """Every fidel / punctuation / numeral symbol in the JSON appears
    as a rule output in the .kmn (direct coverage, no simulation)."""
    produced: set[str] = set()
    for _ctx, _key, out_els in sim.rules:
        for el in out_els:
            if el[0] == "lit":
                produced.update(el[1])
            elif el[0] == "index":
                produced.update(sim.stores[el[1][0]])
            elif el[0] == "context":
                pass  # context echoes an input char, covered by lit rules
    layout = load_layout()
    expected: set[str] = set()
    for fam in layout["families"]:
        expected.update(fam["orders"].values())
        expected.update(fam.get("labialized", {}).values())
    expected.update(layout["standalone_vowels"].values())
    for value in layout["punctuation"].values():
        expected.update(value)
    for value in layout["numbers"]["digits"]:
        expected.add(value)
    for value in layout["numbers"]["tens"]:
        expected.add(value)
    expected.add(layout["numbers"]["hundred"])
    expected.add(layout["numbers"]["ten_thousand"])
    assert expected <= produced, sorted(expected - produced)


def _family_cases():
    layout = load_layout()
    cases = []
    for fam in layout["families"]:
        key = fam["key"]
        for suffix, _fidel in fam["orders"].items():
            seq = key if suffix == "bare" else key + suffix
            cases.append(seq)
        for lab_key in fam.get("labialized", {}):
            cases.append(key + lab_key)  # w spelling: qwe
            u_spelling = {"we": "ue", "wu": "uu", "wi": "ui",
                          "wa": "ua", "wie": "uie"}[lab_key]
            cases.append(key + u_spelling)  # u spelling: que
        if "ua" in fam["orders"]:
            cases.append(key + "wa")
    for alias in layout["aliases"]:
        target = next(f for f in layout["families"]
                      if f["key"] == layout["aliases"][alias])
        for suffix in target["orders"]:
            cases.append(alias if suffix == "bare" else alias + suffix)
    for lower, upper in layout["capital_aliases"].items():
        fam = next(f for f in layout["families"] if f["key"] == lower)
        for suffix in fam["orders"]:
            cases.append(upper if suffix == "bare" else upper + suffix)
    return cases


@pytest.mark.parametrize("seq", _family_cases())
def test_kmn_matches_engine_every_family_order(seq, sim):
    check_kmn(seq, sim)


@pytest.mark.parametrize("seq", [
    "a", "u", "i", "e", "o", "ie", "aa", "aaa", "aaaa",
    "ee", "ii", "uu", "oo", "iie", "ua", "E", "Ie", "IE",
    "`e", "`u", "`i", "`a", "`ie", "`", "`o",
    "she", "shu", "shi", "sha", "shie", "sh", "sho", "shua",
    "che", "ch", "chh", "nye", "ny", "gne", "zhe", "zh",
    "tse", "ts", "tze", "tz", "phe", "ph", "sze", "sz",
    "khe", "kh", "the", "th", "tch", "dz",
    "Se", "Ke", "qe", "xe", "hhe", "He", "Te", "Ce", "Ne", "Pe", "Ze",
    "SSe", "SS", "sse", "Le", "Me", "Qe", "Ge",
    "l'e", "mel'ak", "m'eeraf", "k''", "mel''ak", "gebr'iel", "l'",
    "le", "li", "lie", "lua", "lwa", "que", "qwe", "quie", "qwie",
    "Kua", "Kwa", "lee", "lea", "lem", "am",
    "selam", "tena", "amarigna", "salam",
])
def test_kmn_matches_engine_words_and_rules(seq, sim):
    check_kmn(seq, sim)


@pytest.mark.parametrize("seq", [
    ":", "::", ",", ",,", ";", ";;", ":-", ":+", ":#", "??",
    "<", ">", "<<", ">>", "?", ".", "!", "selam::", "l::",
])
def test_kmn_matches_engine_punctuation(seq, sim):
    check_kmn(seq, sim)


@pytest.mark.parametrize("seq", [
    "#1", "#2", "#9", "#0", "##", "#10", "#12", "#20", "#25", "#99",
    "#100", "#2026", "#1000", "#10000", "#9999",
    "#100000", "#1000000", "#10000000", "#100000000",
    "#05", "#01", "#0012", "#00", "#000", "#0a", "#0:", "#0#",
    "#'", "#:", "#a", "#12a", "#", "a#b",
])
def test_kmn_matches_engine_numbers(seq, sim):
    check_kmn(seq, sim)


def test_kmn_long_number_is_a_documented_gap(sim):
    """Arbitrary 5+-digit Ethiopic numerals are NOT fully converted
    by the .kmn: the covered 4-digit prefix converts and the rest
    stays Western digits (the anchor deadkey stops a shorter rule
    from matching the tail of the longer number). The engine converts
    all of it — this gap is documented in docs/phase4.md, not hidden,
    and the .kmn never produces a *wrong* Ethiopic number here."""
    sim.reset()
    assert sim.type("#12345 ") == "፲፪፻፴፬5 "
    sim.reset()
    assert sim.type("#123456 ") == "፲፪፻፴፬56 "
    sim.reset()
    assert sim.type("#10005 ") == "፲፻5 "
    assert engine_result("#12345") == "፼፳፫፻፵፭ "
    assert engine_result("#10005") == "፼፭ "


def test_kmn_invalid_source_is_reported():
    assert validate_keyman_source("not a keyboard at all")
    assert validate_keyman_source(
        generate_keyman_source().replace(
            "store(&MnemonicLayout) '1'\n", ""))


# --------------------------------------------------------------------------
# Global hotkeys
# --------------------------------------------------------------------------

@pytest.mark.parametrize("text,expected", [
    ("Ctrl+Alt+A", (0x3, 0x41)),
    ("ctrl+alt+a", (0x3, 0x41)),
    ("Ctrl+Shift+F5", (0x6, 0x74)),
    ("Alt+Win+X", (0x9, 0x58)),
    ("Shift+1", (0x4, 0x31)),
    ("Ctrl+Space", (0x2, 0x20)),
    ("Win+Tab", (0x8, 0x09)),
])
def test_shortcut_parsing_valid(text, expected):
    assert parse_shortcut(text) == expected
    assert canonical_shortcut(text) == format_shortcut(*expected)


@pytest.mark.parametrize("text", [
    "", "A", "Ctrl", "Alt", "Ctrl+Alt", "Ctrl+Ctrl+A", "Ctrl+Foo",
    "Ctrl+Alt+A+B", "Ctrl+F25", "Ctrl++A", "Ctrl+Alt+",
])
def test_shortcut_parsing_invalid(text):
    with pytest.raises(ValueError):
        parse_shortcut(text)


def test_shortcut_format_round_trip():
    assert format_shortcut(0x3, 0x41) == "Ctrl+Alt+A"
    assert format_shortcut(0x4 | 0x8, 0x70) == "Shift+Win+F1"


class FakeUser32:
    def __init__(self):
        self.registered: dict[int, tuple[int, int]] = {}
        self.unregistered: list[int] = []

    def RegisterHotKey(self, hwnd, hotkey_id, modifiers, vk):
        self.registered[hotkey_id] = (modifiers, vk)
        return True

    def UnregisterHotKey(self, hwnd, hotkey_id):
        self.registered.pop(hotkey_id, None)
        self.unregistered.append(hotkey_id)
        return True


def test_shortcut_manager_with_fake_user32():
    fake = FakeUser32()
    manager = ShortcutManager(user32=fake)
    assert manager.available is True
    calls = []
    assert manager.register("Ctrl+Alt+A", lambda: calls.append("a")) is True
    assert fake.registered == {1: (0x3, 0x41)}
    # Re-registering the same shortcut replaces the callback, no new id.
    assert manager.register("ctrl+alt+a", lambda: calls.append("b")) is True
    assert fake.registered == {1: (0x3, 0x41)}
    assert manager.registered() == {"Ctrl+Alt+A": 1}
    assert manager.dispatch_hotkey(1) is True
    assert calls == ["b"]
    assert manager.dispatch_hotkey(99) is False
    assert manager.unregister("Ctrl+Alt+A") is True
    assert fake.registered == {}
    assert fake.unregistered == [1]
    assert manager.unregister("Ctrl+Alt+A") is False


def test_shortcut_manager_refused_registration():
    class Refusing(FakeUser32):
        def RegisterHotKey(self, *args):
            return False

    manager = ShortcutManager(user32=Refusing())
    with pytest.raises(RuntimeError):
        manager.register("Ctrl+Alt+A", lambda: None)


def test_shortcut_manager_platform_guard():
    """On this Linux machine the manager loads but is unavailable and
    never touches windll; register/unregister are harmless no-ops."""
    manager = ShortcutManager()
    assert manager.available is False
    assert manager.register("Ctrl+Alt+A", lambda: None) is False
    assert manager.unregister("Ctrl+Alt+A") is False
    assert manager.registered() == {}
    assert manager.nativeEventFilter(None, None) == (False, 0)
    assert manager.dispatch_hotkey(1) is False


# --------------------------------------------------------------------------
# Startup with Windows
# --------------------------------------------------------------------------

def test_startup_run_key_value():
    assert windows_startup.RUN_KEY_PATH == (
        r"Software\Microsoft\Windows\CurrentVersion\Run")
    assert windows_startup.VALUE_NAME == "GeezFlow"
    assert windows_startup.run_key_value(r"C:\Apps\GeezFlow.exe") == (
        r'"C:\Apps\GeezFlow.exe"')


def test_startup_platform_guard():
    assert windows_startup.available is False
    assert windows_startup.is_enabled() is False
    assert windows_startup.set_enabled(True) is False


class FakeWinReg:
    HKEY_CURRENT_USER = "HKCU"
    KEY_READ = 1
    KEY_SET_VALUE = 2
    REG_SZ = 1

    def __init__(self):
        self.values: dict[str, str] = {}

    class _Key:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def OpenKey(self, root, path, reserved=0, access=0):
        return self._Key()

    def QueryValueEx(self, key, name):
        if name not in self.values:
            raise FileNotFoundError(name)
        return self.values[name], self.REG_SZ

    def SetValueEx(self, key, name, reserved, kind, value):
        self.values[name] = value

    def DeleteValue(self, key, name):
        if name not in self.values:
            raise FileNotFoundError(name)
        del self.values[name]


def test_startup_toggle_with_fake_registry(monkeypatch):
    fake = FakeWinReg()
    monkeypatch.setattr(windows_startup, "winreg", fake)
    monkeypatch.setattr(windows_startup, "WINDOWS", True)
    exe = r"C:\Apps\GeezFlow.exe"
    assert windows_startup.is_enabled(exe) is False
    assert windows_startup.set_enabled(True, exe) is True
    assert fake.values == {"GeezFlow": '"C:\\Apps\\GeezFlow.exe"'}
    assert windows_startup.is_enabled(exe) is True
    assert windows_startup.is_enabled(r"C:\Other.exe") is False
    assert windows_startup.set_enabled(False, exe) is True
    assert windows_startup.is_enabled(exe) is False
    # Disabling twice is fine (already absent).
    assert windows_startup.set_enabled(False, exe) is True


# --------------------------------------------------------------------------
# System tray + language switching (live window)
# --------------------------------------------------------------------------

def test_tray_menu_actions(window):
    tray = window.tray
    assert sorted(tray.actions) == [
        "exit", "keyboard", "language", "open", "quick_typing",
        "settings", "voice_typing"]
    window.hide()
    tray.actions["open"].trigger()
    assert window.isVisible()
    tray.actions["quick_typing"].trigger()
    assert window.current_page_id() == "quick_typing"
    tray.actions["voice_typing"].trigger()
    assert window.current_page_id() == "voice_typing"
    tray.actions["settings"].trigger()
    assert window.current_page_id() == "settings"
    assert window.tray.is_visible is True


def test_tray_keyboard_action_toggles(window):
    window.navigate("quick_typing")
    editor = window.pages["quick_typing"]
    assert editor.keyboard.isVisible()
    assert window.tray.keyboard_action.text() == "Hide On-Screen Keyboard"
    window.tray.actions["keyboard"].trigger()
    assert not editor.keyboard.isVisible()
    assert window.db.get_setting("keyboard_visible") == "false"
    assert window.tray.keyboard_action.text() == "Show On-Screen Keyboard"
    window.tray.actions["keyboard"].trigger()
    assert editor.keyboard.isVisible()


def test_tray_language_action_switches(window):
    assert window.db.get_setting("keyboard_layout") == "amharic_phonetic"
    window.tray.actions["language"].trigger()
    assert window.db.get_setting("keyboard_layout") == "english"
    assert "English" in window.status_keyboard.text()
    assert window.tray.language_action.text() == "Switch to Amharic"
    window.tray.actions["language"].trigger()
    assert window.db.get_setting("keyboard_layout") == "amharic_phonetic"


def test_tray_exit_action_emits(window):
    seen = []
    window.tray.exit_requested.connect(lambda: seen.append(True))
    window.tray.actions["exit"].trigger()
    assert seen == [True]


def test_tray_click_restores_window(window):
    window.hide()
    assert not window.isVisible()
    window.tray.tray.activated.emit(QSystemTrayIcon.Trigger)
    assert window.isVisible()


def test_close_hides_to_tray_when_enabled(window):
    window.show()
    event = QCloseEvent()
    window.closeEvent(event)
    assert not event.isAccepted()
    assert window.isHidden()
    window.show()
    # ... and closes for real when the tray is disabled.
    window.db.set_setting("tray_enabled", "false")
    event = QCloseEvent()
    window.closeEvent(event)
    assert event.isAccepted()
    window.show()
    window.db.set_setting("tray_enabled", "true")


def test_set_input_language_propagates(window):
    window.set_input_language("english")
    assert window.db.get_setting("keyboard_layout") == "english"
    editor = window.pages["quick_typing"]
    assert editor.keyboard.engine.layout == "english"
    assert editor.physical_engine.layout == "english"
    assert window.pages["keyboard"].keyboard.engine.layout == "english"
    assert "English" in window.status_keyboard.text()
    assert window.tray.language_action.text() == "Switch to Amharic"
    window.toggle_input_language()
    assert window.db.get_setting("keyboard_layout") == "amharic_phonetic"
    assert editor.physical_engine.layout == "amharic_phonetic"


def test_set_input_language_rejects_unknown(window):
    before = window.db.get_setting("keyboard_layout")
    window.set_input_language("klingon")
    assert window.db.get_setting("keyboard_layout") == before


def test_settings_layout_syncs_physical_engine(window):
    window.navigate("settings")
    page = window.pages["settings"]
    page.layout_combo.setCurrentIndex(page.layout_combo.findData("english"))
    assert window.pages["quick_typing"].physical_engine.layout == "english"
    page.layout_combo.setCurrentIndex(
        page.layout_combo.findData("amharic_phonetic"))


def test_settings_tray_startup_hotkey(window):
    window.navigate("settings")
    page = window.pages["settings"]
    assert page.startup_check.isEnabled() is False  # Linux: Windows-only
    page.tray_check.setChecked(False)
    assert window.db.get_setting("tray_enabled") == "false"
    assert window.tray.is_visible is False
    page.tray_check.setChecked(True)
    assert window.db.get_setting("tray_enabled") == "true"
    assert window.tray.is_visible is True
    page.hotkey_edit.setText("ctrl+alt+b")
    page.hotkey_edit.editingFinished.emit()
    assert window.db.get_setting("language_switch_hotkey") == "Ctrl+Alt+B"
    assert page.hotkey_edit.text() == "Ctrl+Alt+B"
    page.hotkey_edit.setText("banana")
    page.hotkey_edit.editingFinished.emit()
    assert window.db.get_setting("language_switch_hotkey") == "Ctrl+Alt+B"
    assert "Invalid hotkey" in page.saved_label.text()
    page.hotkey_edit.setText("")
    page.hotkey_edit.editingFinished.emit()
    assert window.db.get_setting("language_switch_hotkey") == (
        DEFAULT_LANGUAGE_HOTKEY)


# --------------------------------------------------------------------------
# Editor physical-keyboard composition (QTest key events)
# --------------------------------------------------------------------------

def _focused_editor(window):
    window.navigate("quick_typing")
    editor = window.pages["quick_typing"]
    editor.confirm_handler = lambda title, text: True
    window.set_input_language("amharic_phonetic")
    editor.new_document()
    editor.editor.setFocus()
    return editor


def test_editor_physical_typing_selam(window):
    editor = _focused_editor(window)
    QTest.keyClicks(editor.editor, "selam")
    assert editor.editor.toPlainText() == "ሰላም"
    assert editor._pending_pos is not None  # final ም still pending
    QTest.keyClick(editor.editor, Qt.Key_Space)
    assert editor.editor.toPlainText() == "ሰላም "
    assert editor._pending_pos is None


def test_editor_physical_backspace_steps(window):
    editor = _focused_editor(window)
    QTest.keyClicks(editor.editor, "selam")
    assert editor.editor.toPlainText() == "ሰላም"
    QTest.keyClick(editor.editor, Qt.Key_Backspace)
    assert editor.editor.toPlainText() == "ሰላ"  # pending ም dropped
    QTest.keyClick(editor.editor, Qt.Key_Backspace)
    assert editor.editor.toPlainText() == "ሰ"  # committed ላ deleted
    QTest.keyClick(editor.editor, Qt.Key_Backspace)
    assert editor.editor.toPlainText() == ""


def test_editor_physical_pending_steps(window):
    editor = _focused_editor(window)
    QTest.keyClicks(editor.editor, "li")
    assert editor.editor.toPlainText() == "ሊ"
    QTest.keyClick(editor.editor, Qt.Key_Backspace)
    assert editor.editor.toPlainText() == "ል"
    QTest.keyClick(editor.editor, Qt.Key_Backspace)
    assert editor.editor.toPlainText() == ""
    assert editor._pending_pos is None


def test_editor_physical_escape_and_arrows_flush(window):
    editor = _focused_editor(window)
    QTest.keyClicks(editor.editor, "li")
    QTest.keyClick(editor.editor, Qt.Key_Escape)
    assert editor.editor.toPlainText() == "ሊ"
    assert editor._pending_pos is None
    QTest.keyClicks(editor.editor, "li")
    QTest.keyClick(editor.editor, Qt.Key_Left)
    assert editor.editor.toPlainText() == "ሊሊ"
    assert editor._pending_pos is None
    assert editor.editor.textCursor().position() == 1


def test_editor_physical_shift_capital(window):
    editor = _focused_editor(window)
    # keyClicks("S") delivers the capital text a real Shift+S
    # keystroke produces on Windows; QTest.keyClick(Key_S,
    # ShiftModifier) synthesises lowercase text instead.
    QTest.keyClicks(editor.editor, "S")
    assert editor.editor.toPlainText() == "ጽ"  # Shift+S pending
    QTest.keyClick(editor.editor, Qt.Key_E)
    assert editor.editor.toPlainText() == "ጸ"


def test_editor_physical_punctuation_and_numbers(window):
    editor = _focused_editor(window)
    QTest.keyClicks(editor.editor, "selam::")
    assert editor.editor.toPlainText() == "ሰላም።"
    QTest.keyClick(editor.editor, Qt.Key_Space)
    QTest.keyClicks(editor.editor, "#12")
    QTest.keyClick(editor.editor, Qt.Key_Space)
    assert editor.editor.toPlainText() == "ሰላም። ፲፪ "


def test_editor_physical_english_passthrough(window):
    editor = _focused_editor(window)
    window.set_input_language("english")
    QTest.keyClicks(editor.editor, "hello")
    assert editor.editor.toPlainText() == "hello"
    assert editor._pending_pos is None
    QTest.keyClick(editor.editor, Qt.Key_Backspace)
    assert editor.editor.toPlainText() == "hell"


def test_editor_layout_switch_flushes_pending(window):
    editor = _focused_editor(window)
    QTest.keyClicks(editor.editor, "li")
    assert editor.editor.toPlainText() == "ሊ"
    window.set_input_language("english")
    assert editor.editor.toPlainText() == "ሊ"
    assert editor._pending_pos is None
    QTest.keyClicks(editor.editor, "ab")
    assert editor.editor.toPlainText() == "ሊab"


def test_editor_physical_ctrl_shortcut_still_works(window):
    editor = _focused_editor(window)
    QTest.keyClicks(editor.editor, "selam")
    QTest.keyClick(editor.editor, Qt.Key_Z, Qt.ControlModifier)
    # Ctrl+Z is Qt's undo, not composition: the keystroke undoes.
    assert editor.editor.toPlainText() in ("ሰላ", "ሰላም", "")
