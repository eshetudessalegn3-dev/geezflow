# GeezFlow — Phase 3 (Amharic keyboard engine) notes

Date: 2026-12-05. Built and tested on Linux (this machine), headless
(`QT_QPA_PLATFORM=offscreen`); **no Windows run has happened yet**.

Phase 1–2's 46 tests still pass (2 of them updated for the new
composition semantics — see "Tests" below); Phase 3 adds 636 new
tests (682 total), and the smoke runner grows from 49 to 60 checks,
all passing.

## What was implemented

### 1. Phonetic composition engine (`engine/keyboard/engine.py`)

The Phase 2 direct-insertion internals are replaced by a real
composition engine. The public interface is **exactly unchanged**:
`press_key(key)`, `backspace() -> bool`, `commit() -> str`,
`set_layout(layout)`, plus the `shift_active` / `caps_active` /
`display_label(key)` members. Two read-only members are **added**
(nothing existing changed): `pending_raw` / `pending_text` /
`has_pending`, and a `flush()` method that forces all pending input
out. The engine is still pure Python with no Qt imports.

### 2. Layout data (`keyboard_layouts/amharic/phonetic.json`)

The single source of truth the engine loads at construction time
(`KeyboardEngine(layout_path=...)` can point at another file, which
the tests prove by editing a copy). The JSON holds 33 consonant
families (orders + labialised forms), 11 digraph aliases, 13 capital
aliases, 30 standalone-vowel sequences, 15 punctuation entries and
the Ethiopic numeral symbols. The engine builds one sequence →
fidel table from it, plus the set of proper prefixes used for
longest-match parsing. If the JSON is missing or broken the engine
falls back to an identical built-in copy and sets
`used_fallback_layout = True` (never a silent wrong character).

### 3. Mapping table

Suffix pattern per consonant family (GFF): bare key → 6th order;
`+e` → 1st; `+u` → 2nd; `+i` → 3rd; `+a` → 4th; `+ie` → 5th;
`+o` → 7th; `+ua` → 8th (labialised wa form; `lwa` also works).
Labialised q/g/k/K/hh families take a second vowel after `u` or `w`:
`que`/`qwe` → ቈ, `quu`/`qwu` → ቍ, `qui`/`qwi` → ቊ,
`qua`/`qwa` → ቋ, `quie`/`qwie` → ቌ (same for g, k, K, hh).

| Key | 1st (+e) | 2nd (+u) | 3rd (+i) | 4th (+a) | 5th (+ie) | 6th (bare) | 7th (+o) | 8th (+ua) |
|-----|----------|----------|----------|----------|-----------|------------|----------|-----------|
| h | ሀ | ሁ | ሂ | ሃ | ሄ | ህ | ሆ | ሇ |
| l | ለ | ሉ | ሊ | ላ | ሌ | ል | ሎ | ሏ |
| H | ሐ | ሑ | ሒ | ሓ | ሔ | ሕ | ሖ | ሗ |
| m | መ | ሙ | ሚ | ማ | ሜ | ም | ሞ | ሟ |
| ss | ሠ | ሡ | ሢ | ሣ | ሤ | ሥ | ሦ | ሧ |
| r | ረ | ሩ | ሪ | ራ | ሬ | ር | ሮ | ሯ |
| s | ሰ | ሱ | ሲ | ሳ | ሴ | ስ | ሶ | ሷ |
| x | ሸ | ሹ | ሺ | ሻ | ሼ | ሽ | ሾ | ሿ |
| q | ቀ | ቁ | ቂ | ቃ | ቄ | ቅ | ቆ | ቋ* |
| b | በ | ቡ | ቢ | ባ | ቤ | ብ | ቦ | ቧ |
| v | ቨ | ቩ | ቪ | ቫ | ቬ | ቭ | ቮ | ቯ |
| t | ተ | ቱ | ቲ | ታ | ቴ | ት | ቶ | ቷ |
| c | ቸ | ቹ | ቺ | ቻ | ቼ | ች | ቾ | ቿ |
| hh | ኀ | ኁ | ኂ | ኃ | ኄ | ኅ | ኆ | ኋ* |
| n | ነ | ኑ | ኒ | ና | ኔ | ን | ኖ | ኗ |
| N | ኘ | ኙ | ኚ | ኛ | ኜ | ኝ | ኞ | ኟ |
| ` | ዐ | ዑ | ዒ | ዓ | ዔ | ዕ | ዖ | —† |
| k | ከ | ኩ | ኪ | ካ | ኬ | ክ | ኮ | ኳ* |
| K | ኸ | ኹ | ኺ | ኻ | ኼ | ኽ | ኾ | ዃ* |
| w | ወ | ዉ | ዊ | ዋ | ዌ | ው | ዎ | ዏ |
| z | ዘ | ዙ | ዚ | ዛ | ዜ | ዝ | ዞ | ዟ |
| Z | ዠ | ዡ | ዢ | ዣ | ዤ | ዥ | ዦ | ዧ |
| y | የ | ዩ | ዪ | ያ | ዬ | ይ | ዮ | ዯ |
| d | ደ | ዱ | ዲ | ዳ | ዴ | ድ | ዶ | ዷ |
| j | ጀ | ጁ | ጂ | ጃ | ጄ | ጅ | ጆ | ጇ |
| g | ገ | ጉ | ጊ | ጋ | ጌ | ግ | ጎ | ጓ* |
| T | ጠ | ጡ | ጢ | ጣ | ጤ | ጥ | ጦ | ጧ |
| C | ጨ | ጩ | ጪ | ጫ | ጬ | ጭ | ጮ | ጯ |
| P | ጰ | ጱ | ጲ | ጳ | ጴ | ጵ | ጶ | ጷ |
| S | ጸ | ጹ | ጺ | ጻ | ጼ | ጽ | ጾ | ጿ |
| SS | ፀ | ፁ | ፂ | ፃ | ፄ | ፅ | ፆ | ፇ |
| f | ፈ | ፉ | ፊ | ፋ | ፌ | ፍ | ፎ | ፏ |
| p | ፐ | ፑ | ፒ | ፓ | ፔ | ፕ | ፖ | ፗ |

\* Labialised families (q, hh, k, K, g) have 7 orders in GFF; their
wa form *is* the labialised one (`qua` → ቋ). The Unicode 8th-slot
characters (ቇ ኇ ኯ ጏ) are not Amharic forms in GFF and are not typed.
† The backtick (pharyngeal) family has no 8th form in Unicode
(U+12D7 is unassigned); K likewise (U+12BF unassigned) — `Kua`/`Kwa`
reach its labialised wa form ዃ instead.

**Capital aliases** (same family as the lowercase key, GFF `[lL]`
notation): L, M, R, B, V, Q, G, J, F, W, Y, D, X. **Distinct
capitals:** H → ሐ, S → ጸ, T → ጠ, C → ጨ, N → ኘ, K → ኸ, Z → ዠ,
P → ጰ, SS → ፀ.

**Standalone vowels** (no consonant): `a` → አ, `u` → ኡ, `i` → ኢ,
`e` → እ, `o` → ኦ, `ie` → ኤ, `aa` → ዓ, `aaa` → ዐ, `aaaa` → ኣ,
`ee` → ዕ, `ii` → ዒ, `uu` → ዑ, `oo` → ዖ, `iie` → ዔ, `ua` → ኧ.
A lone capital `E` → ኤ (SERA convention); other capitals match
their lowercase vowel (`A` → አ, `U` → ኡ, …).

**Digraph aliases** (spell exactly like the target family):
`sh` → ሸ, `ch` → ቸ, `ny`/`gn` → ኘ, `zh` → ዠ, `ts` → ጸ,
`tz` → ፅ, `ph` → ጰ, `ss` → ሠ, `hh` → ኀ, `kh` → ኸ, `th` → ጠ,
`sz` → ሠ. Digraphs are lowercase only: Shift+S is the ጸ family,
not ሸ. **`tch` and `dz` are NOT implemented**: no source verified
them as single families, and they split naturally at the longest
match (`tch` → ትች, `dz` → ድዝ).

### 4. Corrections to the task brief's examples

The brief's parenthetical examples disagreed with the verified GFF
standard in three places. GFF wins (verified against the source
below); the engine implements GFF, and the tests pin it:

* `S` → **ጸ** (not ሠ; ሠ is `ss`).
* `K` → **ኸ** (not ቀ; ቀ is `q`/`Q`).
* `X` → **ሸ** (not ኀ; ኀ is `hh`).
* Shift+S → the ጸ family. The brief's "Shift+S → ሠ family" is the
  same error as the first bullet.

### 5. Apostrophe rule (GFF)

* `'` after a pending consonant commits its 6th-order form and
  separates the next vowel: `l'e` → ልእ, `mel'ak` → መልአክ,
  `m'eeraf` → ምዕራፍ.
* `''` types one literal ASCII apostrophe: `k''` → ክ',
  `mel''ak` → መል'አክ.
* A lone trailing `'` is consumed as a separator and produces
  nothing (`l'` + Space → ል + space). Use `''` for a literal
  apostrophe at the end of a word.

### 6. Backspace rule

Backspace steps back through the composition one raw keystroke at a
time: pending `lie` → `li` → `l` → empty, and only then does a
further backspace return False (the editor deletes a committed
character). Syllables already flushed but not yet returned by
`commit()` are restored into the pending buffer as their canonical
keystrokes (`ላ` → `la`), so backspace still steps through them
instead of deleting editor text. The same stepping applies to
pending Ethiopic numbers (`#12` → `#1` → `#`) and punctuation
(`::` → `:` → empty). `backspace()` returns True when it consumed a
pending step / queued character, False when the editor must delete.

### 7. Commit boundaries and `commit()` semantics

Boundaries: Space, Enter, Tab, Escape, arrow keys, and any
punctuation character that cannot extend the pending sequence. A
boundary flushes the pending syllable first, then the boundary
character itself. `commit()` returns only text that is *final* — a
complete sequence no longer sequence extends (`le` → ለ, `lie` →
ሌ) — plus anything already flushed. A pending syllable that a longer
sequence could still extend (`l`, `li`, `sh`, `#12`, `'`) stays
pending and `commit()` returns `""` for it; the on-screen keyboard
shows it in the pending line instead of inserting it. `flush()`
forces everything out (used by the keyboard's Commit button and by
arrow/Escape handling). There is **no composition timeout**: a
pending syllable waits until the next key or an explicit boundary /
commit. That is a deliberate decision — a timeout would commit
mid-syllable while the user is thinking, and the pending line makes
the state visible.

### 8. Punctuation and numbers

Ethiopic punctuation (GFF typing table): `:` → ፡, `::` → ።,
`,` → ፣, `,,` → ፥, `;` → ፤, `:-` → ፦, `:+` → ፠, `:#` → ፨,
`??` → ፧, `<` → ‹, `>` → ›, `<<` → «, `>>` → ». Escapes
(documented by GFF): `;;` → `;`, `##` → `#`. `:::` is *not* an
escape — it composes as ። + ፡. All other Western punctuation
(`.`, `!`, `?` alone, …) passes through unchanged; `.` does **not**
become ። (type `::` for that).

Ethiopic numerals (GFF): `#` + decimal digits, converted
algorithmically (additive two-digit groups): `#1` → ፩ … `#9` → ፱,
`#10` → ፲, `#20` → ፳, `#90` → ፺, `#12` → ፲፪, `#25` → ፳፭,
`#100` → ፻, `#1000` → ፲፻, `#10000` → ፼, `#2026` → ፳፻፳፮,
up to `#99999999` → ፼፼. `#0` → `0` (no Ethiopic zero exists).
Plain digits `0`–`9` without `#` stay Western.

### 9. Capitalization

Shift is one-shot, Caps Lock latches (as in Phase 2). In the Amharic
layout a shifted letter is the capital-family key: Shift+S → `S` →
the ጸ family, Shift+T → ጠ, Shift+H → ሐ, Shift+K → ኸ, Shift+X →
ሸ (same family as `x`). Vowel suffixes are case-insensitive per
GFF (`+[eE]`): `TE`, `Te` and `te` all work, so Caps Lock does not
break typing. In the English layout the engine is plain Latin
passthrough exactly as in Phase 2 — no composition, no pending
syllables.

### 10. Keyboard nav page (`ui/keyboard_page.py`)

Replaces the Phase 3 placeholder: layout selector (persists the
`keyboard_layout` setting and syncs the editor keyboard), a live
test-typing area with its own on-screen keyboard, pending /
committed status lines, a Commit button (flushes pending), a Clear
button, and a fidel reference table built from the loaded JSON (one
row per family, 8 orders). It honestly labels system-wide typing as
Phase 4 work.

### 11. On-screen keyboard labels (`ui/keyboard_widget.py`)

Labels now come from the layout data: the 6th-order (bare) fidel of
each key's family (`h` → ህ, `l` → ል, `s` → ስ, `S` → ጽ, …) instead
of the Phase 2 first-order labels (`h` → ሀ). With Shift/Caps active
the capital-family label is shown. A pending line above the keys
shows the uncommitted syllable (`Pending: ሊ  (li)`). Arrow keys and
Escape now flush pending into the editor before moving the cursor /
closing, so a pending syllable is never lost. A `pending_changed`
signal (preview, raw) is added for the keyboard page. The editor
page needed **no** changes: committed text still arrives through
`insert_text` exactly as before.

## Decisions

* `commit()` is "take what is ready", not "flush everything": the
  widget calls it after every key click, and flushing extendable
  pending there would break composition (`l` + `e` would give ልእ
  instead of ለ). `flush()` is the explicit escape hatch.
* The pending syllable is shown in the keyboard's pending line, not
  inserted into the editor as a preview character: inserting and
  then replacing it in `QPlainTextEdit` would fight undo history and
  cursor movement. Inline IME-style composition in the editor is
  Phase 4 work.
* Unknown keys pass through literally (digits, Western punctuation)
  rather than producing a wrong fidel. Every Latin letter is mapped,
  so a letter can never fall through.
* No composition timeout (see §7).

## Sources

* Ge'ez Frontier Foundation (GFF) Amharic keyboard help, Keyman:
  https://help.keyman.com/keyboard/gff_amharic/3.2.1/gff_amharic
  — typing tables (families, orders, labialised forms), punctuation
  table, numerals (`#` + digits), apostrophe rule, `;;` / `##`
  escapes. Primary source for every family mapping.
* GFF Amharic Typing Manual (English):
  https://help.keyman.com/keyboard/gff_amharic_classic/2.0/AmharicTyping-English.pdf
  — same tables; confirms `??` → ፧ and the apostrophe examples.
* https://shobfree.com/amharic-phonetic-typing-geez-fidel — digraph
  aliases (`sh`/`ch`/`ny`/`zh`/`ts`/`tz`, `sz`, `kh`), `E` → ኤ,
  labialised `qw`/`kw`/`gw` spellings, backtick → ዐ family.
* https://www.onlinekeyboards.net/amharic (transliteration list) —
  `gn` → ኘ, `ph` → ጰ, `th` → ጥ.
* Unicode Standard, Ethiopic block (U+1200–U+137F) — every fidel
  code point in the JSON was generated from its code point and
  checked against `unicodedata` (each form must be an
  `ETHIOPIC SYLLABLE`); this caught that K and the backtick family
  have no 8th form (U+12BF / U+12D7 unassigned).

## Tests

* `pytest tests/` — **682 passed** (46 Phase 1–2 + 636 Phase 3). New file `tests/test_keyboard_phase3.py`:
  L family × 8 orders explicitly; every family × every order
  generated from the JSON (~600 parametrized cases, including both
  labialised spellings, digraph aliases and capital aliases);
  standalone vowels; digraphs (+ `tch`/`dz` proving they split);
  apostrophe (separate / literal / trailing-consumed); punctuation
  (both systems); numbers (both systems); capitals / Shift / Caps;
  backspace step-by-step (including restoring flushed syllables);
  longest-match (`li` vs `lie`, `sh` vs `she`); commit boundaries;
  layout switching; JSON editability (edited copy changes the
  engine) and missing-JSON fallback; keyboard page + editor pending
  behaviour through the real window.
* Two Phase 2 tests were **updated for the new semantics** (their
  old assertions described direct insertion, which Phase 3 replaces
  by design): `test_engine_amharic_phonetic_labels_direct` and
  `test_keyboard_amharic_layout_inserts_syllable` in
  `tests/test_keyboard.py`. All other 44 Phase 1–2 tests pass
  unchanged.
* `python tests/smoke_run.py` — 60/60 checks pass (was 49; +11
  Phase 3 checks: composition longest-match, commit, word,
  punctuation, number, keyboard page, test-area typing, pending
  display, Commit, layout sync ×2).
* All headless (`QT_QPA_PLATFORM=offscreen`). No Windows run yet.

## Dependencies

None added. `requirements.txt` unchanged apart from the header
comment (still PySide6-Essentials 6.12.1, pytest 9.2.0,
python-docx 1.1.0).

## Known limitations

* **Not run on Windows yet** (same as Phases 1–2).
* Physical-keyboard typing directly into the editor still bypasses
  the engine (it always did — the editor is a plain
  `QPlainTextEdit`); phonetic composition applies to the on-screen
  keyboard and the keyboard page. System-wide / physical-keyboard
  composition is Phase 4.
* No composition timeout (deliberate; see §7).
* The pending syllable is visible in the keyboard's pending line,
  not inline in the editor text.
* `tch` / `dz` digraphs are intentionally not implemented (see §3).
* The labialised families' Unicode 8th-slot characters (ቇ ኇ ኯ ጏ)
  are not typable (see §3) — they are not Amharic forms in GFF.
* Amharic UI labels remain a first pass by a non-native speaker
  (Phase 1 note); the keyboard page body is English for now.
