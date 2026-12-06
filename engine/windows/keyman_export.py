"""GeezFlow Keyman keyboard exporter — Phase 4 (system-wide typing).

Generates a Keyman keyboard source file (``.kmn``) from the same
``keyboard_layouts/amharic/phonetic.json`` the in-app engine loads, so
the system-wide keyboard and the in-app engine can never drift apart:
edit the JSON, regenerate, and both change together.

The generated file is ``keyboard_layouts/amharic/geezflow.kmn``. It is
a *source* file: compiling it to a distributable ``.kmp`` package needs
Keyman Developer on Windows (or the ``kmc`` command-line compiler) and
is NOT done here — see ``docs/phase4.md`` for the user steps. The
generated keyboard is UNVERIFIED on Windows: it has been checked
headlessly (structure validation + a rule simulator in
``tests/test_windows_phase4.py`` + a real ``kmc`` compile when the
compiler is available), but nobody has typed with it in Word/Notepad/
Chrome yet.

How the mapping is expressed in Keyman (.kmn) terms
---------------------------------------------------
Keyman has no "pending syllable": every keystroke produces output
immediately. Composition is simulated with the 6th-order fidel as a
visible placeholder, exactly like the GFF Amharic keyboard this mapping
is compatible with:

* A consonant key outputs its 6th-order fidel: ``l`` -> ``ል``.
* A vowel key after it *replaces* that fidel with the right order,
  via ``any()``/``index()`` stores: ``any(c6) + "e" > index(o1, 1)``
  turns ``ል`` + ``e`` into ``ለ``. The 5th order comes from the 3rd
  (``ሊ`` + ``e`` -> ``ሌ``) and the 8th from the 2nd
  (``ሉ`` + ``a`` -> ``ሏ``); labialised families take a second vowel
  after their 2nd-order form (``ቁ`` + ``e`` -> ``ቈ``).
* A keystroke that matches no composition rule falls through to a
  fallback rule that keeps the fidel on screen and appends the key's
  plain output (``any(fidel) + "e" > context "እ"``), so typing a
  vowel after a finished syllable gives e.g. ``ለእ``, exactly like
  the engine. Rules are emitted most-specific-first: Keyman tries
  rules in file order, so number rules (longest context first),
  digraph/deadkey rules and composition rules all precede the
  fallbacks, which precede the bare single-key rules.
* ``w`` spellings (``lwa``, ``qwe``) and the apostrophe use deadkeys
  (``dk()``): the deadkey is invisible, the 6th-order fidel stays on
  screen, and the *next* keystroke resolves it. A deadkey that is
  followed by a key with no deadkey rule is dropped by Keyman and the
  key is processed normally — the generator still emits explicit
  deadkey fallback rules for letters, digits, punctuation, space and
  apostrophe, so only Enter/Tab/arrows after a deadkey rely on that
  drop behaviour (see ``docs/phase4.md``; to be verified on Windows).
* Ethiopic numerals use an invisible anchor deadkey ``dk(num)``:
  ``#`` outputs only ``dk(num)``; the first digit replaces it with
  the fidel while keeping the anchor in front (``dk(num) + "1" >
  dk(num) "፩"``), and each following digit replaces the numeral so
  far (``dk(num) "፩" + "2" > dk(num) "፲፪"``, ...). Because every
  numeral rule's context starts with the anchor, a shorter rule can
  never match the tail of a longer number — an earlier design without
  the anchor produced a *wrong* Ethiopic number for 5+ digits (the
  234-rule firing inside 12345). Append rules are generated for
  every number 1–999 x digit 0–9 (results up to 9999) plus the
  powers-of-ten chain up to 10**8. Longer numbers fall back to
  Western digits after the covered prefix (``#12345`` ->
  ``፲፪፻፴፬5``) — a documented gap vs the engine, which converts up
  to 99,999,999. Leading zeros collapse like the engine
  (``#05`` -> ``፭``, ``#0012`` -> ``፲፪``) because ``0`` after the
  anchor stays a Western ``0`` until a non-zero digit or a boundary
  resolves it. A lone ``#`` resolves through the ``dk(num)``
  boundary rules (space, letters, punctuation, apostrophe); only
  Enter/Tab/arrows after a bare ``#`` rely on Keyman's deadkey drop
  and lose the ``#``. Backspace inside a numeral then typing more
  digits also diverges (the engine keeps the Western digit string;
  the .kmn only has the Ethiopic form) — delete the whole number
  and retype it.
* The one digraph whose output equals its context (``ch`` -> ``ች``)
  needs a deadkey too: without one, a second ``h`` could not be told
  apart from the digraph's own ``h`` (``chh`` must give ``ችህ``,
  not ``ቸ``). Every other digraph's output differs from its context,
  so the changed character itself carries the state.

Mnemonic layout (``store(&MnemonicLayout) '1'``) is used, so ``"S"``
means Shift+S and ``"s"`` means unshifted s — the same case rule the
engine applies. Caps Lock therefore behaves like Shift, as in the
engine.

Known divergences from the engine (all documented in docs/phase4.md):
``w`` after a 6th-order form commits through the deadkey rules above;
``lw`` + space gives ``ልው`` + space (the deadkey fallbacks cover it);
a 5+-digit Ethiopic numeral is not fully converted (covered prefix
+ Western digits remain, e.g. ``#12345`` -> ``፲፪፻፴፬5``); a bare
``#`` followed by Enter/Tab/arrows loses the ``#`` (deadkey drop);
backspace inside a numeral, then more digits, diverges from the
engine (delete the whole number and retype it).
"""

import json
import unicodedata
from pathlib import Path

KMN_ID = "geezflow"
KMN_NAME = "GeezFlow Amharic Phonetic"
KMN_VERSION = "1.0.0"          # keyboard version (store &KEYBOARDVERSION)
KEYMAN_VERSION = "10.0"        # minimum Keyman version the source targets
LAYOUT_PATH = (
    Path(__file__).resolve().parents[2]
    / "keyboard_layouts" / "amharic" / "phonetic.json"
)
DEFAULT_OUTPUT = (
    Path(__file__).resolve().parents[2]
    / "keyboard_layouts" / "amharic" / "geezflow.kmn"
)

# Vowel keys (lower + upper) and what they produce on their own.
VOWELS = "aeiouAEIOU"
VOWEL_OUT = "አእኢኦኡአእኢኦኡ"

# Single-character keys that are consonants (letters except a/e/i/o/u,
# both cases) plus the backtick family key. Aligned with CONSONANT_OUT:
# the bare (6th-order) fidel each key produces on its own.
CONSONANT_KEYS = "bcdfghjklmnpqrstvwxyzBCDFGHJKLMNPQRSTVWXYZ`"
CONSONANT_OUT = (
    # b c d f g h j k l m n p q r s t v w x y z
    "ብችድፍግህጅክልምንፕቅርስቭትውሽይዝ"
    # B C D F G H J K L M N P Q R S T V W X Y Z
    "ብጭድፍግሕጅኽልምኝጵቅርጽጥቭውሸይዝ"
    "ዕ"  # `
)

DIGITS = "0123456789"

# Punctuation keys that can follow a deadkey: the JSON's single-char
# punctuation keys, plus Western punctuation that passes through
# unchanged. Aligned with PUNCT_OUT. (Backslash and double-quote are
# deliberately absent: they cannot appear in a .kmn store string.)
PUNCT_KEYS = ":,;<>?#-+./!()[]{}"
PUNCT_OUT = "፡፣፤‹›?#-+./!()[]{}"

# ASCII letters that are vowels (for the "not a vowel" split).
_VOWEL_SET = set("aeiouAEIOU")


def _load_layout(layout_path=None) -> dict:
    path = Path(layout_path) if layout_path else LAYOUT_PATH
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _ethiopic_number(digits: str, numbers: dict) -> str:
    """Convert a decimal digit string to Ethiopic numerals.

    Same additive two-digit-group algorithm as
    ``engine.keyboard.engine.KeyboardEngine._to_ethiopic_number``
    (reimplemented here from the JSON's digit/tens tables so this
    module only depends on the JSON, not on engine internals). The
    test suite proves the two agree on every number the .kmn covers.
    """
    if not digits or not digits.isdigit():
        return digits
    value = int(digits)
    if value == 0:
        return "0"
    if value > 99_999_999:
        return digits
    d = numbers["digits"]
    tens = numbers["tens"]
    hundred = numbers["hundred"]
    ten_thousand = numbers["ten_thousand"]
    magnitudes = ["", hundred, ten_thousand,
                  hundred + ten_thousand, ten_thousand + ten_thousand]
    out: list[str] = []
    rest, index = value, 0
    while rest > 0:
        group = rest % 100
        rest //= 100
        if group:
            t, o = divmod(group, 10)
            chunk = ""
            if t:
                chunk += tens[t - 1]
            if o:
                chunk += d[o - 1]
            if index == 0:
                out.append(chunk)
            else:
                if group == 1:
                    chunk = ""
                out.append(chunk + magnitudes[index])
        index += 1
    return "".join(reversed(out))


def _is_fidel(char: str) -> bool:
    return unicodedata.name(char, "").startswith("ETHIOPIC SYLLABLE")


def _q(text: str) -> str:
    """A .kmn double-quoted string literal."""
    return f'"{text}"'


def _dk_name(family_key: str) -> str:
    """Deadkey name for a family's ``w`` spelling (``w_<key>``)."""
    safe = family_key.replace("`", "bt")
    return f"w_{safe}"


def generate_keyman_source(layout_path=None) -> str:
    """Build the complete .kmn source text from the layout JSON."""
    layout = _load_layout(layout_path)
    families = layout["families"]
    aliases = layout.get("aliases", {})
    capital_aliases = layout.get("capital_aliases", {})
    vowels = layout.get("standalone_vowels", {})
    punctuation = layout.get("punctuation", {})
    numbers = layout.get("numbers", {})

    fam_by_key = {f["key"]: f for f in families}
    bare = {f["key"]: f["orders"]["bare"] for f in families}

    # -- aligned order stores (family order, 33 entries each) ---------
    def order_store(order: str) -> str:
        return "".join(f["orders"][order] for f in families)

    c6 = order_store("bare")
    o1, o2, o3, o4, o5, o7 = (order_store(o) for o in
                              ("e", "u", "i", "a", "ie", "o"))
    lab_fams = [f for f in families if f.get("labialized")]
    plain8_fams = [f for f in families
                   if "ua" in f["orders"] and not f.get("labialized")]
    c2nl = "".join(f["orders"]["u"] for f in plain8_fams)
    o8 = "".join(f["orders"]["ua"] for f in plain8_fams)
    c2lab = "".join(f["orders"]["u"] for f in lab_fams)
    lab_we = "".join(f["labialized"]["we"] for f in lab_fams)
    lab_wu = "".join(f["labialized"]["wu"] for f in lab_fams)
    lab_wi = "".join(f["labialized"]["wi"] for f in lab_fams)
    lab_wa = "".join(f["labialized"]["wa"] for f in lab_fams)
    lab_wie = "".join(f["labialized"]["wie"] for f in lab_fams)

    # Every fidel that can be the last character on screen.
    fidel_chars = sorted(
        {ch for f in families for ch in f["orders"].values()}
        | {ch for f in families for ch in f.get("labialized", {}).values()}
        | {ch for ch in vowels.values() if _is_fidel(ch)})
    fidel = "".join(fidel_chars)

    lines: list[str] = []
    add = lines.append

    # -- header --------------------------------------------------------
    add(f"c {KMN_NAME}.kmn — generated by GeezFlow "
        f"(engine/windows/keyman_export.py) from phonetic.json.")
    add("c DO NOT EDIT BY HAND: regenerate after editing the JSON:")
    add("c   python -m engine.windows.keyman_export")
    add("c Mapping: Ge'ez Frontier Foundation (GFF) Amharic keyboard,")
    add("c as loaded from keyboard_layouts/amharic/phonetic.json.")
    add("c System-wide typing via free Keyman for Windows; this file is")
    add("c UNVERIFIED on Windows — see docs/phase4.md before relying")
    add("c on it in Word/Notepad/Chrome. Inside GeezFlow, the same")
    add("c mapping is typed by engine/keyboard/engine.py.")
    add(f"store(&VERSION) '{KEYMAN_VERSION}'")
    add(f"store(&NAME) '{KMN_NAME}'")
    add("store(&COPYRIGHT) 'Copyright (c) 2026 GeezFlow contributors. "
        "MIT License.'")
    add(f"store(&KEYBOARDVERSION) '{layout.get('version', KMN_VERSION)}'")
    add("store(&MnemonicLayout) '1'")
    add("begin Unicode > use(main)")
    add("")

    # -- stores ----------------------------------------------------------
    def store(name: str, value: str) -> None:
        add(f"store({name}) {_q(value)}")

    store("c6", c6)
    store("c3", o3)
    store("o1", o1)
    store("o2", o2)
    store("o3", o3)
    store("o4", o4)
    store("o5", o5)
    store("o7", o7)
    store("c2nl", c2nl)
    store("o8", o8)
    store("c2lab", c2lab)
    store("labwe", lab_we)
    store("labwu", lab_wu)
    store("labwi", lab_wi)
    store("labwa", lab_wa)
    store("clabwi", lab_wi)
    store("labwie", lab_wie)
    store("fidel", fidel)
    store("conskeys", CONSONANT_KEYS)
    store("consout", CONSONANT_OUT)
    store("vowels", VOWELS)
    store("vowelout", VOWEL_OUT)
    # Vowel subsets for the "w"-deadkey fallbacks: the specific vowel
    # rules above already cover "a"/"A" (plain families) and
    # "e"/"u"/"i"/"a" (labialised families), so the fallback stores
    # exclude those keys — otherwise kmc flags the fallback rule as
    # unreachable (KM020AE) and may drop it.
    store("vowelsnoa", "eiouEIOU")
    store("voweloutnoa", "እኢኦኡእኢኦኡ")
    store("vowelso", "oO")
    store("vowelouto", "ኦኦ")
    store("digits", DIGITS)
    store("punctkeys", PUNCT_KEYS)
    store("punctout", PUNCT_OUT)
    # Same as punctkeys/punctout without '#': the dk(num) boundary
    # rules use these because the explicit dk(num) + "#" rules cover
    # '#' first — leaving '#' in the store made kmc flag the any()
    # rules as unreachable (KM020AE), the same overlap the
    # vowelsnoa/vowelso stores avoid for the w-deadkey fallbacks.
    store("punctkeysnohash", PUNCT_KEYS.replace("#", ""))
    store("punctoutnohash", PUNCT_OUT.replace("#", ""))
    add("")

    add("group(main) using keys")
    add("")

    rules: list[tuple[int, str]] = []  # (sort key, rule line); emitted in order

    def rule(text: str, section: int) -> None:
        rules.append((section, text))

    # -- A. Ethiopic numerals (longest context first) -------------------
    # The number is anchored by an invisible deadkey dk(num): '#' on
    # its own outputs only dk(num), so every numeral rule's context
    # starts at the number's first digit and a shorter rule can never
    # match the tail of a longer number (without the anchor, the
    # 234-rule fired inside 12345 and produced a wrong Ethiopic
    # number). A lone '#' resolves through the dk(num) boundary
    # rules below (space / letters / punctuation / apostrophe);
    # Enter/Tab/arrows after a bare '#' rely on Keyman's deadkey
    # drop and lose the '#'.
    num_rules: list[tuple[str, str, str]] = []  # (context, key, output)
    for n in range(1, 1000):
        ctx = _ethiopic_number(str(n), numbers)
        for d in range(10):
            num_rules.append(
                (ctx, str(d), _ethiopic_number(str(10 * n + d), numbers)))
    # Powers of ten beyond 9999: 10**4 .. 10**8 via a trailing zero.
    for exp in range(4, 9):
        ctx = _ethiopic_number(str(10 ** (exp - 1)), numbers)
        num_rules.append(
            (ctx, "0", _ethiopic_number(str(10 ** exp), numbers)))
    num_rules.sort(key=lambda r: (-len(r[0]), r[0], r[1]))
    for ctx, key, out in num_rules:
        rule(f'dk(num) {_q(ctx)} + {_q(key)} > dk(num) {_q(out)}', 10)
    # First digit (1-9): '#' + digit -> the fidel, anchor kept.
    for d in range(1, 10):
        rule(f'dk(num) + {_q(str(d))} > dk(num) '
             f'{_q(numbers["digits"][d - 1])}', 10)
    # Leading zeros: '#' + '0' keeps a Western '0' under the anchor,
    # so '#05' -> 5 and '#0012' -> 12 like the engine (int() strips
    # leading zeros); '#0' alone resolves to '0' at a boundary.
    rule('dk(num) + "0" > dk(num) "0"', 10)
    rule('dk(num) "0" + "0" > dk(num) "0"', 10)
    for d in range(1, 10):
        rule(f'dk(num) "0" + {_q(str(d))} > dk(num) '
             f'{_q(numbers["digits"][d - 1])}', 10)
    # '##' escape and '#' after a zero number (the '#' of the new
    # number stays pending under a fresh anchor).
    rule('dk(num) + "#" > "#"  c ## escape: literal #', 10)
    rule('dk(num) "0" + "#" > "0" dk(num)', 10)
    # Apostrophe after '#': consumed, the '#' appears (engine: "#'" -> "#").
    rule('dk(num) + "\'" > "#"', 10)
    rule('dk(num) "0" + "\'" > "0"', 10)
    # Bare '#' followed by something that is not a digit: the '#'
    # appears and the key types normally. The explicit '#' rules
    # above come first: '#' is in punctkeys, so the any(punctkeys)
    # rule would swallow the '##' escape otherwise.
    rule('dk(num) + " " > "# "', 10)
    rule('dk(num) + any(vowels) > "#" index(vowelout, 2)', 10)
    rule('dk(num) + any(conskeys) > "#" index(consout, 2)', 10)
    rule('dk(num) + any(punctkeysnohash) > "#" index(punctoutnohash, 2)', 10)
    rule('dk(num) "0" + " " > "0 "', 10)
    rule('dk(num) "0" + any(vowels) > "0" index(vowelout, 3)', 10)
    rule('dk(num) "0" + any(conskeys) > "0" index(consout, 3)', 10)
    rule('dk(num) "0" + any(punctkeysnohash) > "0" index(punctoutnohash, 3)', 10)

    # -- B. Ethiopic punctuation (context rules) -------------------------
    punct_ctx = [
        ("፡", ":", "።"), ("፣", ",", "፥"), ("፤", ";", ";"),
        ("፡", "-", "፦"), ("፡", "+", "፠"), ("፡", "#", "፨"),
        ("?", "?", "፧"), ("‹", "<", "«"), ("›", ">", "»"),
    ]
    for ctx, key, out in punct_ctx:
        rule(f"{_q(ctx)} + {_q(key)} > {_q(out)}", 20)

    # -- C. Standalone-vowel chains ---------------------------------------
    chains = [
        ("አ", "a", "ዓ"), ("ዓ", "a", "ዐ"), ("ዐ", "a", "ኣ"),
        ("እ", "e", "ዕ"), ("ኢ", "i", "ዒ"), ("ኡ", "u", "ዑ"),
        ("ኦ", "o", "ዖ"), ("ኢ", "e", "ኤ"), ("ዒ", "e", "ዔ"),
        ("ኡ", "a", "ኧ"),
    ]
    for ctx, key, out in chains:
        for variant in (key, key.upper()):
            rule(f"{_q(ctx)} + {_q(variant)} > {_q(out)}", 30)

    # -- D. Digraphs (incl. the identity digraph "ch": deadkey) ----------
    def digraph_rule(first_key: str, second_key: str, target_key: str):
        """(context, key, output) for a two-keystroke family alias."""
        first_fam = fam_by_key[first_key]
        return bare[first_fam["key"]], second_key, bare[target_key]

    seen_digraphs: set[tuple[str, str, str]] = set()

    def emit_digraph(ctx: str, key: str, out: str) -> None:
        if (ctx, key, out) in seen_digraphs:
            return
        seen_digraphs.add((ctx, key, out))
        if ctx == out:
            # Identity digraph ("ch": c already IS the target family).
            # A plain rule could not tell the digraph's own keystroke
            # from the next syllable's (chh must give ችህ, not ቸ),
            # so the keystroke sets a deadkey instead.
            dk = "dk_ch"
            rule(f"{_q(ctx)} + {_q(key)} > {_q(ctx)} dk({dk})", 40)
            target = fam_by_key["c"]
            for vowel, order in (("e", "e"), ("u", "u"), ("i", "i"),
                                 ("a", "a"), ("o", "o")):
                for variant in (vowel, vowel.upper()):
                    rule(f"{_q(ctx)} dk({dk}) + {_q(variant)} > "
                         f"{_q(target['orders'][order])}", 41)
            rule(f"{_q(ctx)} dk({dk}) + any(conskeys) > "
                 f"{_q(ctx)} index(consout, 3)", 42)
            rule(f"{_q(ctx)} dk({dk}) + any(digits) > "
                 f"{_q(ctx)} index(digits, 3)", 42)
            rule(f"{_q(ctx)} dk({dk}) + any(punctkeys) > "
                 f"{_q(ctx)} index(punctout, 3)", 42)
            rule(f"{_q(ctx)} dk({dk}) + {_q(' ')} > {_q(ctx + ' ')}", 42)
            rule(f"{_q(ctx)} dk({dk}) + {_q(chr(39))} > "
                 f"{_q(ctx)} dk(apost)", 42)
        else:
            rule(f"{_q(ctx)} + {_q(key)} > {_q(out)}", 40)

    for alias, target in aliases.items():
        emit_digraph(*digraph_rule(alias[0], alias[1], target))
    for fam in families:  # multi-char family keys (ss, hh, SS)
        if len(fam["key"]) == 2:
            emit_digraph(*digraph_rule(fam["key"][0], fam["key"][1],
                                       fam["key"]))

    # -- E. "w" spellings (deadkey per family) -----------------------------
    for fam in families:
        key = fam["key"]
        lab = fam.get("labialized")
        has_ua = "ua" in fam["orders"]
        if not lab and not has_ua:
            continue  # backtick family: no wa form
        f6 = fam["orders"]["bare"]
        dk = _dk_name(key)
        rule(f"{_q(f6)} + {_q('w')} > {_q(f6)} dk({dk})", 50)
        if lab:
            for vowel, lab_key in (("e", "we"), ("u", "wu"), ("i", "wi"),
                                   ("a", "wa")):
                for variant in (vowel, vowel.upper()):
                    rule(f"{_q(f6)} dk({dk}) + {_q(variant)} > "
                         f"{_q(lab[lab_key])}", 51)
        else:
            for variant in ("a", "A"):
                rule(f"{_q(f6)} dk({dk}) + {_q(variant)} > "
                     f"{_q(fam['orders']['ua'])}", 51)
        # Fallbacks: the "w" resolves to ው and the next key is typed
        # normally (this is what the engine does when "lw"/"qw" cannot
        # extend: ል + ው, then the next keystroke). The vowel fallback
        # excludes the vowels the specific rules above already cover.
        vowel_store, vowel_out = (
            ("vowelso", "vowelouto") if lab else ("vowelsnoa", "voweloutnoa"))
        rule(f"{_q(f6)} dk({dk}) + any({vowel_store}) > "
             f"{_q(f6 + 'ው')} index({vowel_out}, 3)", 52)
        rule(f"{_q(f6)} dk({dk}) + any(conskeys) > "
             f"{_q(f6 + 'ው')} index(consout, 3)", 52)
        rule(f"{_q(f6)} dk({dk}) + any(digits) > "
             f"{_q(f6 + 'ው')} index(digits, 3)", 52)
        rule(f"{_q(f6)} dk({dk}) + any(punctkeys) > "
             f"{_q(f6 + 'ው')} index(punctout, 3)", 52)
        rule(f"{_q(f6)} dk({dk}) + {_q(' ')} > {_q(f6 + 'ው ')}", 52)
        rule(f"{_q(f6)} dk({dk}) + {_q(chr(39))} > "
             f"{_q(f6 + 'ው')} dk(apost)", 52)

    # -- F. Apostrophe (deadkey; GFF rule) ----------------------------------
    rule("dk(apost) + any(vowels) > index(vowelout, 2)", 60)
    rule("dk(apost) + any(conskeys) > index(consout, 2)", 60)
    rule("dk(apost) + any(digits) > index(digits, 2)", 60)
    rule("dk(apost) + any(punctkeys) > index(punctout, 2)", 60)
    rule(f"dk(apost) + {_q(' ')} > {_q(' ')}", 60)
    rule(f"dk(apost) + {_q(chr(39))} > {_q(chr(39))}  "
         f"c '' types one literal apostrophe", 60)
    # The bare apostrophe rule comes LAST in this section: a deadkey
    # rule above must win when one is already pending.
    rule(f"+ {_q(chr(39))} > dk(apost)", 61)

    # -- G. Vowel composition (any/index stores) ---------------------------
    def comp(ctx_store: str, out_store: str, keys: str) -> None:
        for key in keys:
            for variant in (key, key.upper()):
                rule(f"any({ctx_store}) + {_q(variant)} > "
                     f"index({out_store}, 1)", 70)

    comp("c6", "o1", "e")
    comp("c6", "o2", "u")
    comp("c6", "o3", "i")
    comp("c6", "o4", "a")
    comp("c6", "o7", "o")
    comp("c3", "o5", "e")
    comp("c2nl", "o8", "a")
    comp("c2lab", "labwe", "e")
    comp("c2lab", "labwu", "u")
    comp("c2lab", "labwi", "i")
    comp("c2lab", "labwa", "a")
    comp("clabwi", "labwie", "e")

    # -- H. Fallbacks: vowel/consonant after a finished syllable ----------
    for key, out in (("e", "እ"), ("i", "ኢ"), ("o", "ኦ"),
                     ("u", "ኡ"), ("a", "አ")):
        for variant in (key, key.upper()):
            rule(f"any(fidel) + {_q(variant)} > context {_q(out)}", 80)
    rule("any(fidel) + any(conskeys) > context index(consout, 2)", 80)

    # -- I. Bare single keys ------------------------------------------------
    for fam in families:
        if len(fam["key"]) == 1:
            rule(f"+ {_q(fam['key'])} > {_q(fam['orders']['bare'])}", 90)
    for lower, upper in capital_aliases.items():
        rule(f"+ {_q(upper)} > {_q(bare[lower])}", 90)
    for key, out in (("a", "አ"), ("e", "እ"), ("i", "ኢ"),
                     ("o", "ኦ"), ("u", "ኡ"), ("A", "አ"), ("E", "ኤ"),
                     ("I", "ኢ"), ("O", "ኦ"), ("U", "ኡ")):
        rule(f"+ {_q(key)} > {_q(out)}", 90)
    for key, out in punctuation.items():
        if len(key) == 1 and key not in ("?",):
            rule(f"+ {_q(key)} > {_q(out)}", 90)
    # '#' on its own outputs only the number anchor deadkey dk(num):
    # the first digit (or a boundary rule) decides what it becomes.
    rule(f"+ {_q('#')} > dk(num)", 90)

    rules.sort(key=lambda r: r[0])
    for _, text in rules:
        add(text)
    add("")
    return "\n".join(lines)


def export_keyman_keyboard(layout_path=None, output_path=None) -> Path:
    """Generate the .kmn from the JSON and write it; return its path."""
    out = Path(output_path) if output_path else DEFAULT_OUTPUT
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(generate_keyman_source(layout_path), encoding="utf-8")
    return out


def validate_keyman_source(text: str) -> list[str]:
    """Headless structural checks on .kmn source; returns error strings.

    This is NOT a compiler: it checks the headers, store declarations,
    group structure and per-line balance that can be checked without
    Keyman. A real compile (``kmc``) is the stronger check — see
    ``docs/phase4.md``.
    """
    errors: list[str] = []
    for store in ("&VERSION", "&NAME", "&COPYRIGHT", "&KEYBOARDVERSION",
                  "&MnemonicLayout"):
        if f"store({store})" not in text:
            errors.append(f"missing header store {store}")
    if "begin Unicode > use(main)" not in text:
        errors.append("missing 'begin Unicode > use(main)'")
    if "group(main) using keys" not in text:
        errors.append("missing 'group(main) using keys'")
    declared: set[str] = set()
    used: set[str] = set()
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("c "):
            continue
        if stripped.count('"') % 2:
            errors.append(f"unbalanced quotes: {stripped[:80]}")
        if stripped.count("(") != stripped.count(")"):
            errors.append(f"unbalanced parentheses: {stripped[:80]}")
        if stripped.startswith("store("):
            name = stripped[len("store("):].split(")")[0]
            if not name.startswith("&"):
                declared.add(name)
        for token in ("any(", "index("):
            start = 0
            while True:
                i = stripped.find(token, start)
                if i < 0:
                    break
                name = stripped[i + len(token):].split(")")[0].split(",")[0]
                used.add(name.strip())
                start = i + len(token)
    for name in sorted(used - declared):
        errors.append(f"rule uses undeclared store '{name}'")
    if ">" not in text.split("group(main)", 1)[-1]:
        errors.append("no rules found in group(main)")
    return errors


if __name__ == "__main__":
    import sys

    path = export_keyman_keyboard(
        sys.argv[1] if len(sys.argv) > 1 else None,
        sys.argv[2] if len(sys.argv) > 2 else None)
    problems = validate_keyman_source(path.read_text(encoding="utf-8"))
    print(f"wrote {path} ({path.stat().st_size} bytes)")
    if problems:
        print("validation problems:")
        for problem in problems:
            print(f"  - {problem}")
        raise SystemExit(1)
    print("headless validation OK")
