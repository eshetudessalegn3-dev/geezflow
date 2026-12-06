"""GeezFlow keyboard engine — Phase 3 (phonetic composition).

Public interface (stable since Phase 2 — the UI call sites in
``ui/keyboard_widget.py`` call only these methods):

    engine = KeyboardEngine(layout="english")
    engine.press_key("h")          # feed one keystroke
    text = engine.commit()         # -> text ready to insert ("" if a
                                   #    syllable is still pending)
    engine.backspace()             # -> True if a pending step / queued
                                   #    character was consumed, False if
                                   #    the editor must delete a char
    engine.press_key("Shift")      # one-shot shift for the next key
    engine.press_key("CapsLock")   # latching caps lock
    engine.set_layout("amharic_phonetic")

Phase 3 behaviour — PHONETIC COMPOSITION (GFF-compatible, see
``keyboard_layouts/amharic/phonetic.json``, the single source of truth,
and ``docs/phase3.md`` for the full table and sources):

* One consonant key + vowel suffixes make one fidel syllable:
  bare key -> 6th order, +e -> 1st, +u -> 2nd, +i -> 3rd, +a -> 4th,
  +ie -> 5th, +o -> 7th, +ua -> 8th (labialised wa form).
  E.g. ``l`` -> ``le`` -> ``lu`` -> ``li`` -> ``la`` -> ``lie`` ->
  ``l`` -> ``lo`` -> ``lua`` gives ``ለ ሉ ሊ ላ ሌ ል ሎ ሏ``.
* Longest-match parsing: a syllable stays pending while the next
  keystroke could still extend it (``li`` waits because ``lie`` is
  longer). ``commit()`` returns only syllables that are final — a
  complete sequence that no longer sequence extends — plus anything
  already flushed by a boundary. ``flush()`` forces everything out.
* Pending-input buffer: ``pending_raw`` is the raw keystrokes so far,
  ``pending_text`` is the fidel preview of the longest complete match
  ("" when the pending text has no complete match yet). Commit
  boundaries are Space, punctuation, Enter, Tab, Escape, or an
  explicit ``commit()``/``flush()``: a boundary flushes the pending
  syllable first, then the boundary character itself.
* Backspace steps back through the composition one raw keystroke at a
  time (``lie`` -> ``li`` -> ``l`` -> empty); only when nothing is
  pending does it return False so the editor deletes a character.
  Syllables already flushed but not yet returned by ``commit()`` are
  restored into the pending buffer (via the canonical keystrokes) so
  backspace still steps through them instead of deleting editor text.
* Apostrophe (GFF rule): ``'`` after a pending consonant commits its
  6th-order form and separates, so ``l'e`` types ``ልእ``; ``''`` types
  one literal apostrophe. A lone trailing ``'`` is consumed as a
  separator (use ``''`` for a literal apostrophe).
* Ethiopic punctuation (``:`` -> ``፡``, ``::`` -> ``።``, ``,`` -> ``፣``,
  ``,,`` -> ``፥``, ``;`` -> ``፤``, ``:-`` -> ``፦``, ``:+`` -> ``፠``,
  ``:#`` -> ``፨``, ``??`` -> ``፧``, ``<``/``>``/``<<``/``>>`` -> quotes),
  Ethiopic numerals (``#12`` -> ``፲፪``), Western digits and other
  punctuation pass through unchanged. ``;;`` -> ``;`` and ``##`` -> ``#``
  are the documented GFF escapes for a literal character.
* Shift/Caps Lock select the capital-family fidel in the Amharic
  layout (Shift+S -> ``ጸ`` family, Shift+T -> ``ጠ``, Shift+H -> ``ሐ``,
  ...). In the English layout the engine is plain passthrough, exactly
  as in Phase 2 (no composition, no pending syllables).
* No composition timeout: a pending syllable waits until the next key
  or an explicit boundary/commit. (See docs/phase3.md.)

The engine is UI-independent (pure Python, no Qt imports) and loads
its mapping from ``keyboard_layouts/amharic/phonetic.json`` at
construction time, so editing the JSON changes the engine's behaviour
without a code change. If the JSON cannot be read, a built-in copy of
the same mapping is used instead and ``used_fallback_layout`` is True.
Unknown keys never silently produce a wrong character: a key with no
mapping passes through literally (digits, Western punctuation) or, for
a letter, is impossible — every Latin letter is mapped.
"""

import json
from pathlib import Path

from app.paths import resource_path

# English shifted characters (Shift + key -> character).
_SHIFT_MAP = {
    "1": "!", "2": "@", "3": "#", "4": "$", "5": "%",
    "6": "^", "7": "&", "8": "*", "9": "(", "0": ")",
    "-": "_", "=": "+", "[": "{", "]": "}", "\\": "|",
    ";": ":", "'": '"', ",": "<", ".": ">", "/": "?",
    "`": "~",
}

# Keys that produce no text (modifiers, navigation, escape).
_NO_TEXT_KEYS = {"Shift", "CapsLock", "Escape", "Left", "Right", "Up", "Down"}

_LAYOUTS = ("english", "amharic_phonetic")

# Suffix -> order index inside a family's "orders" dict. "bare" is the
# 6th order. Kept in code (not JSON) because it is the fixed GFF
# pattern, not per-family data.
_SUFFIXES = ("e", "u", "i", "a", "ie", "bare", "o", "ua")
# Labialised suffix spellings, in (we, wu, wi, wa, wie) order, for the
# q/g/k/K/hh families. Both the u-spelling (que) and the w-spelling
# (qwe) are accepted and map to the same fidel.
_LAB_SUFFIXES_U = ("ue", "uu", "ui", "ua", "uie")
_LAB_SUFFIXES_W = ("we", "wu", "wi", "wa", "wie")

_DEFAULT_LAYOUT_PATH = resource_path(
    "keyboard_layouts", "amharic", "phonetic.json")


def _fallback_layout() -> dict:
    """Built-in copy of phonetic.json, used only if the JSON is unreadable.

    Generated from the same family data; kept minimal here on purpose —
    the JSON file is the source of truth and this fallback only keeps the
    engine working if that file is deleted or broken.
    """
    import unicodedata

    def forms(base, n=8):
        out = []
        for i in range(n):
            c = chr(base + i)
            assert unicodedata.name(c, "?").startswith("ETHIOPIC SYLLABLE")
            out.append(c)
        return out

    families = []
    for key, base, lab in [
        ("h", 0x1200, None), ("l", 0x1208, None), ("H", 0x1210, None),
        ("m", 0x1218, None), ("ss", 0x1220, None), ("r", 0x1228, None),
        ("s", 0x1230, None), ("x", 0x1238, None),
        ("q", 0x1240, (0x1248, 0x124D, 0x124A, 0x124B, 0x124C)),
        ("b", 0x1260, None), ("v", 0x1268, None), ("t", 0x1270, None),
        ("c", 0x1278, None),
        ("hh", 0x1280, (0x1288, 0x128D, 0x128A, 0x128B, 0x128C)),
        ("n", 0x1290, None), ("N", 0x1298, None), ("`", 0x12D0, None),
        ("k", 0x12A8, (0x12B0, 0x12B5, 0x12B2, 0x12B3, 0x12B4)),
        ("K", 0x12B8, (0x12C0, 0x12C5, 0x12C2, 0x12C3, 0x12C4)),
        ("w", 0x12C8, None), ("z", 0x12D8, None), ("Z", 0x12E0, None),
        ("y", 0x12E8, None), ("d", 0x12F0, None), ("j", 0x1300, None),
        ("g", 0x1308, (0x1310, 0x1315, 0x1312, 0x1313, 0x1314)),
        ("T", 0x1320, None), ("C", 0x1328, None), ("P", 0x1330, None),
        ("S", 0x1338, None), ("SS", 0x1340, None), ("f", 0x1348, None),
        ("p", 0x1350, None),
    ]:
        # Labialised families have 7 orders in GFF (see the JSON notes);
        # "`" and "K" have no 8th form in Unicode.
        n = 7 if (lab is not None or key in ("`", "K")) else 8
        entry = {"key": key, "name": key,
                 "orders": dict(zip(_SUFFIXES[:n], forms(base, n)))}
        if lab is not None:
            entry["labialized"] = dict(zip(
                ["we", "wu", "wi", "wa", "wie"], [chr(c) for c in lab]))
        families.append(entry)
    return {
        "id": "amharic_phonetic", "families": families,
        "aliases": {"sh": "x", "ch": "c", "ny": "N", "zh": "Z",
                    "ts": "S", "tz": "SS", "gn": "N", "ph": "P",
                    "sz": "ss", "kh": "K", "th": "T"},
        "capital_aliases": {
            "l": "L", "m": "M", "r": "R", "b": "B", "v": "V", "q": "Q",
            "g": "G", "j": "J", "f": "F", "w": "W", "y": "Y", "d": "D",
            "x": "X"},
        "standalone_vowels": {
            "a": "\u12a0", "u": "\u12a1", "i": "\u12a2", "e": "\u12a5",
            "o": "\u12a6", "ie": "\u12a4", "E": "\u12a4",
            "Ie": "\u12a4", "IE": "\u12a4",
            "aa": "\u12d3", "aaa": "\u12d0", "aaaa": "\u12a3",
            "AA": "\u12d3", "AAA": "\u12d0", "AAAA": "\u12a3",
            "ee": "\u12d5", "ii": "\u12d2", "uu": "\u12d1", "oo": "\u12d6",
            "EE": "\u12d5", "II": "\u12d2", "UU": "\u12d1", "OO": "\u12d6",
            "iie": "\u12d4", "IIE": "\u12d4", "ua": "\u12a7",
            "A": "\u12a0", "U": "\u12a1", "I": "\u12a2", "O": "\u12a6"},
        "punctuation": {
            ":": "\u1361", "::": "\u1362", ",": "\u1363", ",,": "\u1365",
            ";": "\u1364", ";;": ";", ":-": "\u1366", ":+": "\u1360",
            ":#": "\u1368", "?": "?", "??": "\u1367",
            "<": "\u2039", ">": "\u203a", "<<": "\u00ab", ">>": "\u00bb"},
        "numbers": {
            "prefix": "#", "escape": "##",
            "digits": ["\u1369", "\u136a", "\u136b", "\u136c", "\u136d",
                       "\u136e", "\u136f", "\u1370", "\u1371"],
            "tens": ["\u1372", "\u1373", "\u1374", "\u1375", "\u1376",
                     "\u1377", "\u1378", "\u1379", "\u137a"],
            "hundred": "\u137b", "ten_thousand": "\u137c"},
    }


def _load_layout(path: Path | None) -> tuple[dict, bool]:
    """Load the layout JSON; (data, used_fallback)."""
    candidate = Path(path) if path else _DEFAULT_LAYOUT_PATH
    try:
        with open(candidate, encoding="utf-8") as fh:
            return json.load(fh), False
    except (OSError, ValueError):
        return _fallback_layout(), True


def _build_table(layout: dict) -> tuple[dict[str, str], set[str]]:
    """Build the sequence -> fidel table and the set of proper prefixes.

    Sequences come from the JSON families (base key + vowel suffixes,
    labialised spellings, 'wa' 8th-form alias), the digraph aliases,
    the standalone vowels and the punctuation entries.
    """
    table: dict[str, str] = {}
    families = {f["key"]: f for f in layout.get("families", [])}

    def add_family(base_key: str, fam: dict) -> None:
        orders = fam.get("orders", {})

        def variants(suffix: str):
            """All case combinations of a vowel suffix (GFF +[eE]).

            The base key's case is significant (s vs S are different
            families); only the vowel suffix letters vary, so "TE",
            "Te" and "te" all reach the same order.
            """
            if not suffix:
                return [""]
            out = [""]
            for ch in suffix:
                out = [p + c for p in out for c in (ch.lower(), ch.upper())]
            return out

        for suffix, fidel in orders.items():
            if suffix == "bare":
                table[base_key] = fidel
            else:
                for variant in variants(suffix):
                    table[base_key + variant] = fidel
        # 8th form also reachable as base + "wa" (lwa == lua).
        if "ua" in orders:
            for variant in variants("wa"):
                table[base_key + variant] = orders["ua"]
        lab = fam.get("labialized", {})
        if lab:
            # labialised forms: both u-spelling (que) and w-spelling (qwe).
            for u_suf, w_suf, key in zip(
                    _LAB_SUFFIXES_U, _LAB_SUFFIXES_W,
                    ("we", "wu", "wi", "wa", "wie")):
                if key in lab:
                    for variant in variants(u_suf):
                        table[base_key + variant] = lab[key]
                    for variant in variants(w_suf):
                        table[base_key + variant] = lab[key]

    for key, fam in families.items():
        add_family(key, fam)
    for alias, target in layout.get("aliases", {}).items():
        if target in families:
            add_family(alias, families[target])
    for lower, upper in layout.get("capital_aliases", {}).items():
        if lower in families:
            add_family(upper, families[lower])
    for seq, fidel in layout.get("standalone_vowels", {}).items():
        table[seq] = fidel
    for seq, fidel in layout.get("punctuation", {}).items():
        table[seq] = fidel

    prefixes: set[str] = set()
    for seq in table:
        for i in range(1, len(seq)):
            prefixes.add(seq[:i])
    return table, prefixes


class KeyboardEngine:
    """Phonetic composition keyboard engine (Phase 3).

    Pure Python, no Qt. The caller inserts whatever :meth:`commit`
    (or :meth:`flush`) returns; while a syllable is pending the caller
    can read :attr:`pending_text` / :attr:`pending_raw` to show it.
    """

    def __init__(self, layout: str = "english", layout_path=None):
        self._layout_data, self.used_fallback_layout = _load_layout(
            layout_path)
        self.layout_path = (Path(layout_path) if layout_path
                            else _DEFAULT_LAYOUT_PATH)
        self._table, self._prefixes = _build_table(self._layout_data)
        numbers = self._layout_data.get("numbers", {})
        self._num_prefix = numbers.get("prefix", "#")
        self._num_escape = numbers.get("escape", "##")
        self._num_digits = numbers.get("digits", [])
        self._num_tens = numbers.get("tens", [])
        self._num_hundred = numbers.get("hundred", "\u137b")
        self._num_ten_thousand = numbers.get("ten_thousand", "\u137c")
        # Reverse map: fidel -> canonical keystrokes, used to restore a
        # flushed syllable into the pending buffer on backspace. First
        # insertion wins: primary family keys come before digraph aliases
        # and capital aliases, so ላ -> "la" (not "La") and ሸ -> "xe".
        self._reverse: dict[str, str] = {}
        for seq, fidel in self._table.items():
            if len(fidel) == 1 and fidel not in self._reverse:
                self._reverse[fidel] = seq

        self._layout = layout if layout in _LAYOUTS else "english"
        self._shift = False   # one-shot: cleared after the next key
        self._caps = False    # latching
        self._pending = ""    # raw keystrokes of the in-progress syllable
        self._output: list[str] = []  # flushed text, awaiting commit()

    # -- configuration -------------------------------------------------
    @property
    def layout(self) -> str:
        return self._layout

    def set_layout(self, layout: str) -> None:
        """Switch layout; resets Shift/Caps and drops pending input."""
        if layout not in _LAYOUTS:
            raise ValueError(f"unknown keyboard layout: {layout!r}")
        self._layout = layout
        self._shift = False
        self._caps = False
        self._pending = ""
        self._output = []

    @property
    def shift_active(self) -> bool:
        return self._shift

    @property
    def caps_active(self) -> bool:
        return self._caps

    @property
    def layout_data(self) -> dict:
        """The loaded layout JSON (families, aliases, punctuation, ...)."""
        return self._layout_data

    @property
    def pending_raw(self) -> str:
        """Raw keystrokes of the uncommitted syllable ("" when none)."""
        return self._pending

    @property
    def has_pending(self) -> bool:
        return bool(self._pending)

    @property
    def pending_text(self) -> str:
        """Fidel preview of the pending input: the longest complete
        match inside it ("" when it has no complete match yet, e.g.
        the labialised prefix "qw"). For a pending Ethiopic number
        this is the converted numeral so far."""
        if not self._pending:
            return ""
        if self._pending.startswith(self._num_prefix):
            digits = self._pending[1:]
            if not digits:
                return self._num_prefix
            return self._to_ethiopic_number(digits)
        if self._pending == "'":
            return "'"
        out, _rem = self._resolve_one(self._pending)
        return out

    # -- key handling --------------------------------------------------
    def press_key(self, key: str) -> None:
        """Feed one key press. Call :meth:`commit` to get ready text.

        ``key`` is a logical key id: a single printable character, or
        one of "Shift", "CapsLock", "Backspace", "Enter", "Space",
        "Tab", "Escape", "Left", "Right", "Up", "Down".
        """
        if key == "Shift":
            self._shift = not self._shift
            return
        if key == "CapsLock":
            self._caps = not self._caps
            return
        if key == "Backspace":
            self.backspace()
            return
        if key in _NO_TEXT_KEYS:
            # Escape / arrows are commit boundaries in the Amharic
            # layout (flush pending). In English there is no pending
            # input, so they are no-ops and must not touch the queue.
            if self._layout != "english":
                self._flush_pending_full()
            return
        if key == "Enter":
            self._boundary("\n")
        elif key == "Space":
            self._boundary(" ")
        elif key == "Tab":
            self._boundary("\t")
        elif len(key) == 1:
            self._type_char(self._apply_case(key))
        else:
            raise ValueError(f"unknown key: {key!r}")
        # Shift is one-shot: it applies to exactly one key.
        if self._shift:
            self._shift = False

    def _boundary(self, char: str) -> None:
        """A commit boundary: flush pending first, then the boundary."""
        if self._layout == "english":
            # Phase 2 behaviour: boundaries queue exactly like text.
            self._pending += char
            return
        self._flush_pending_full()
        self._output.append(char)

    def _type_char(self, char: str) -> None:
        """Feed one effective (case-applied) printable character."""
        if self._layout == "english":
            self._pending += char
            return
        # Amharic layout: composition.
        if self._pending.startswith(self._num_prefix):
            self._type_in_number(char)
            return
        if self._pending == "'":
            if char == "'":
                # '' -> one literal apostrophe.
                self._output.append("'")
                self._pending = ""
            else:
                # ' was a separator: drop it, start fresh with char.
                self._pending = ""
                self._type_char(char)
            return
        if char == "'":
            self._flush_pending_full()
            self._pending = "'"
            return
        if char == self._num_prefix:
            # '#' starts an Ethiopic number — unless it extends a pending
            # punctuation sequence (":#" -> the paragraph separator).
            if self._pending and (self._pending + char in self._table
                                  or self._pending + char in self._prefixes):
                self._extend_pending(char)
            else:
                self._flush_pending_full()
                self._pending = self._num_prefix
            return
        self._extend_pending(char)

    def _type_in_number(self, char: str) -> None:
        """Feed a character while an Ethiopic number is pending."""
        if char.isdigit():
            self._pending += char
            return
        if char == self._num_prefix and self._pending == self._num_prefix:
            # '##' -> one literal '#'.
            self._output.append(self._num_prefix)
            self._pending = ""
            return
        # Anything else ends the number: convert, then reprocess.
        self._flush_pending_full()
        self._type_char(char)

    def _extend_pending(self, char: str) -> None:
        """Grow the pending syllable by one character (longest-match).

        Loops because flushing the old pending can leave a remainder
        (e.g. "qw" -> "q" resolves, "w" stays) that the new character
        must be tried against.
        """
        while True:
            candidate = self._pending + char
            if candidate in self._table or candidate in self._prefixes:
                self._pending = candidate
                return
            if not self._pending:
                # No pending text and the char starts nothing: literal.
                self._output.append(char)
                return
            out, remainder = self._resolve_one(self._pending)
            self._output.append(out)
            self._pending = remainder

    def _resolve_one(self, text: str) -> tuple[str, str]:
        """Resolve the longest complete table key at the start of text.

        Returns (output, remainder). If no table key matches, the first
        character passes through literally (never a wrong fidel).
        """
        for end in range(len(text), 0, -1):
            head = text[:end]
            if head in self._table:
                return self._table[head], text[end:]
        return text[0], text[1:]

    def _flush_pending_full(self) -> None:
        """Resolve all pending input into the output queue."""
        if not self._pending:
            return
        if self._pending == "'":
            # Lone trailing apostrophe: a separator, produces nothing.
            self._pending = ""
            return
        if self._pending.startswith(self._num_prefix):
            digits = self._pending[1:]
            if digits:
                self._output.append(self._to_ethiopic_number(digits))
            else:
                self._output.append(self._num_prefix)
            self._pending = ""
            return
        while self._pending:
            out, remainder = self._resolve_one(self._pending)
            self._output.append(out)
            self._pending = remainder

    # -- commit / backspace ---------------------------------------------
    def commit(self) -> str:
        """Return text that is ready to insert, then clear it.

        A pending syllable is returned only when it is final — a
        complete sequence that no longer sequence extends (e.g. "le",
        "lie"). A pending syllable that a longer sequence could still
        extend ("l", "li", "sh", "#12", "'") stays pending and this
        returns only what was already flushed ("" when nothing is
        ready). Use :meth:`flush` to force everything out, or press a
        boundary key (Space / Enter / Tab / Escape / punctuation).
        """
        if self._layout == "english":
            text, self._pending = self._pending, ""
            return text
        if self._pending and not self._pending.startswith(self._num_prefix) \
                and self._pending != "'":
            if self._pending in self._table \
                    and self._pending not in self._prefixes:
                self._output.append(self._table[self._pending])
                self._pending = ""
        text = "".join(self._output)
        self._output = []
        return text

    def flush(self) -> str:
        """Force all pending input out (explicit commit).

        Resolves the pending syllable/number in full, including
        syllables that a longer sequence could still extend. A lone
        trailing apostrophe is dropped (it is a separator; use "''"
        for a literal apostrophe). Returns "" when nothing is pending.
        """
        if self._layout == "english":
            return self.commit()
        self._flush_pending_full()
        text = "".join(self._output)
        self._output = []
        return text

    def backspace(self) -> bool:
        """Step back through pending input, then queued output.

        Returns True when a pending keystroke, a queued character or a
        flushed-but-uncommitted syllable was consumed — the editor has
        nothing to delete. Returns False only when nothing is pending
        or queued: the caller must delete one character from the
        active editor itself.
        """
        if self._pending:
            self._pending = self._pending[:-1]
            return True
        if self._output:
            # Pop the last character of the last queued chunk. A flushed
            # syllable goes back into the pending buffer as its canonical
            # keystrokes, so the next backspace steps through it.
            last = self._output[-1]
            char, rest = last[-1], last[:-1]
            if rest:
                self._output[-1] = rest
            else:
                self._output.pop()
            if char in self._reverse:
                self._pending = self._reverse[char]
            return True
        return False

    # -- Ethiopic numerals ------------------------------------------------
    def _to_ethiopic_number(self, digits: str) -> str:
        """Convert a decimal digit string to additive Ethiopic numerals.

        1-9 -> ፩-፱, 10-90 -> ፲-፺, 100 -> ፻, 10000 -> ፼; numbers are
        built from two-digit groups (2026 -> ፳፻፳፮). Zero has no
        Ethiopic numeral and passes through as "0".
        """
        if not digits or not digits.isdigit():
            return digits
        value = int(digits)
        if value == 0:
            return "0"
        if value > 99_999_999:
            return digits  # beyond ፼፼: pass the Western digits through
        # Magnitudes for each two-digit group: units, hundreds, 10000s,
        # millions (100 x 10000), hundred-millions (10000 x 10000).
        magnitudes = ["", self._num_hundred, self._num_ten_thousand,
                      self._num_hundred + self._num_ten_thousand,
                      self._num_ten_thousand + self._num_ten_thousand]
        out: list[str] = []
        rest = value
        index = 0
        while rest > 0:
            group = rest % 100
            rest //= 100
            if group:
                tens, ones = divmod(group, 10)
                chunk = ""
                if tens:
                    chunk += self._num_tens[tens - 1]
                if ones:
                    chunk += self._num_digits[ones - 1]
                if index == 0:
                    out.append(chunk)
                else:
                    # A leading 1 is omitted before a bare magnitude
                    # (100 is ፻, 10000 is ፼, 100,000,000 is ፼፼).
                    if group == 1:
                        chunk = ""
                    out.append(chunk + magnitudes[index])
            index += 1
        return "".join(reversed(out))

    # -- helpers --------------------------------------------------------
    def _apply_case(self, char: str) -> str:
        """Apply Shift/Caps to one printable character.

        In the Amharic layout a shifted letter is the capital-family
        key (Shift+S -> "S" -> the ጸ family); digits/punctuation shift
        exactly as in English.
        """
        if char.isalpha():
            upper = self._caps ^ self._shift
            return char.upper() if upper else char.lower()
        if self._shift:
            return _SHIFT_MAP.get(char, char)
        return char

    def display_label(self, key: str) -> str:
        """Label to show on an on-screen key for the current layout.

        Amharic layout: the 6th-order (bare) fidel of the key's family
        — the character a bare press produces — or the bare vowel for
        vowel keys. With Shift/Caps active the capital-family label is
        shown. English layout: Phase 2 behaviour (shifted label).
        """
        if self._layout == "amharic_phonetic":
            effective = key
            if key.isalpha() and (self._caps ^ self._shift):
                effective = key.upper()
            if effective in self._table:
                return self._table[effective]
            if key in self._table:
                return self._table[key]
            if self._shift:
                return _SHIFT_MAP.get(key, key)
            return key
        if self._shift:
            if key.isalpha():
                return key.upper()
            return _SHIFT_MAP.get(key, key)
        return key
