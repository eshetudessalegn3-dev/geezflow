# Phase 4 — Windows input integration (2026-12-05)

**Status: DONE on Linux, verified headlessly. Nothing in this phase
has run on Windows yet — every Windows-only behaviour below is
marked UNVERIFIED and has a checklist item in §9.**

## 1. Investigation: Keyman vs TSF

The question was how GeezFlow types Amharic *outside its own
window* — in Word, Notepad, Chrome, and every other app — and what
that costs to build.

### Keyman

* **What it is:** a keyboard system (not a single keyboard). Keyman
  for Windows is a free, open-source (MIT licence since Keyman 10.0,
  August 2017) input-method host. A *keyboard* is a plain-text
  source file (`.kmn`) that compiles to a binary (`.kmx`); a
  distributable package (`.kmp`) bundles the `.kmx` with metadata
  (`.kps` package source, `.kpj` project) and optionally an
  on-screen layout (`.kvks`).
* **Tooling:** Keyman Developer is the free Windows IDE for
  authoring keyboards; the command-line compiler `kmc`
  (`@keymanapp/kmc`, npm) runs on Windows, Linux and macOS and
  compiles a single `.kmn` directly (`kmc build file in.kmn -o
  out.kmx`). Current version checked: Keyman 18.0 / kmc 18.0.255.
  Windows 10/11 supported.
* **Language:** header stores (`&VERSION`, `&NAME`, `&COPYRIGHT`,
  `&KEYBOARDVERSION`, `&MnemonicLayout`), `begin Unicode >
  use(main)`, `group() using keys`, `store()` / `any()` /
  `index()` (1-based pairing), `context`, `dk()` deadkeys
  (invisible placeholders; a deadkey in context is not ignored by
  rule matching; deadkeys are ephemeral and reset on field change
  or cursor keys; Backspace deletes adjacent deadkeys). All
  confirmed against the Keyman language reference
  (help.keyman.com/developer/language/reference/).
* **Precedent:** the Ge'ez Frontier Foundation Amharic keyboard
  already exists in the Keyman catalogue (`gff_amharic` 3.3,
  `gff_amharic_classic` 3.0) — the same GFF typing tables Phase 3
  was verified against. GeezFlow's mapping is its own (generated
  from `phonetic.json`), but the *approach* (6th-order fidel as a
  visible placeholder, vowel key replaces it) is the GFF/Keyman
  standard one.
* **Cost to GeezFlow:** a pure-Python generator that turns the
  existing JSON layout into a `.kmn`. No new runtime dependency, no
  C++, no driver, no admin rights for the user (Keyman itself is a
  normal install).

### Windows Text Services Framework (TSF)

* **What it is:** the native Windows input framework. A TIP (Text
  Input Processor) is a COM DLL that implements
  `ITfTextInputProcessor` / `ITfTextInputProcessorEx`
  (`Activate`/`ActivateEx`/`Deactivate`) plus
  `ITfThreadMgrEventSink`, `ITfTextEditSink`, `ITfKeyEventSink`,
  `ITfDisplayAttributeProvider`, a COM class factory, and DLL
  registration — per architecture (x86, x64, ARM64 builds).
* **Scale:** the open-source Mozc Japanese TIP is ~800 lines for
  the text service alone, plus edit sessions, a broker process and
  a renderer. A correct TIP is a C++ project in its own right: COM
  lifetime rules, thread-manager threading, edit sessions, and
  per-app quirks (Word vs Notepad vs browsers behave differently).
* **Cost to GeezFlow:** a separate milestone, not a phase-4 task.
  It would also duplicate the mapping a third time (engine, `.kmn`,
  TIP) unless the TIP is generated from the same JSON.

### Decision

**GeezFlow takes the Keyman route for system-wide typing.** The
generated `.kmn` is the deliverable; the user installs free Keyman
for Windows and imports it (§10). A full native TSF TIP is a
separate C++ milestone for a later phase — it is not faked here,
and nothing in the app claims to *be* a TIP.

## 2. Keyman keyboard generator

`engine/windows/keyman_export.py` (pure Python, reads only the
JSON) generates `keyboard_layouts/amharic/geezflow.kmn`
(10,554 lines, 564,254 bytes) from
`keyboard_layouts/amharic/phonetic.json`, so the in-app engine and
the system-wide keyboard can never drift apart: edit the JSON,
regenerate, both change.

### How composition is simulated

Keyman has no pending syllable, so — like the GFF keyboard — the
6th-order fidel is a visible placeholder and the vowel key
replaces it via `any()`/`index()` stores. The stores are aligned
with the JSON families (33 entries unless noted): `c6`, `c3`,
`o1`–`o5`, `o7`, `c2nl`/`o8` (27 non-labialised families),
`c2lab`/`labwe`/`labwu`/`labwi`/`labwa` (5 labialised families),
`clabwi`/`labwie`, `fidel` (all Ethiopic syllables, sorted,
deduped), `conskeys`/`consout` (43: lowercase + capitals +
backtick), `vowels`/`vowelout`, `digits`, `punctkeys`/`punctout`,
plus `vowelsnoa`/`voweloutnoa` and `vowelso`/`vowelouto` (see
§2.1). Header: `&VERSION '10.0'`, `&NAME 'GeezFlow Amharic
Phonetic'`, `&COPYRIGHT 'Copyright (c) 2026 GeezFlow contributors.
MIT License.'`, `&KEYBOARDVERSION` from the JSON version,
`&MnemonicLayout '1'` (so `"S"` = Shift+S, `"s"` = unshifted s —
the engine's case rule; Caps Lock behaves like Shift).
`&TARGETS` is deliberately omitted (default = all platforms). No
`.kvks` visual keyboard is included.

Rule sections, in file order (Keyman tries rules in order;
most-specific first):

* **A. Ethiopic numerals** — see §2.2.
* **B. Punctuation context rules** — `፡`+`:` → ።, `፣`+`,`
  → ፥, `፤`+`;` → `;`, `፡`+`-` → ፦, `፡`+`+` → ፠, `፡`+`#`
  → ፨, `?`+`?` → ፧, `‹`+`<` → «, `›`+`>` → ».
* **C. Standalone-vowel chains** — አ+a→ዓ, ዓ+a→ዐ, ዐ+a→ኣ,
  እ+e→ዕ, ኢ+i→ዒ, ኡ+u→ዑ, ኦ+o→ዖ, ኢ+e→ኤ, ዒ+e→ዔ, ኡ+a→ኧ
  (both cases).
* **D. Digraphs** — generic rule per alias (context = bare
  first-char family, key = second char, output = bare target
  family); covers all 11 aliases plus multi-char family keys
  (`ss`, `hh`, `SS`), deduped.
* **E. `w` spellings** — per-family deadkeys `dk(w_<key>)`:
  `"F6" + "w" > "F6" dk(w_X)`; labialised vowels e/u/i/a or
  plain `a` give the 8th/labialised form; fallbacks resolve `w`
  to ው and let the next key type normally.
* **F. Apostrophe** — `dk(apost)`: `+ "'" > dk(apost)` LAST in
  its section so deadkey rules win when one is pending; dk rules
  for vowels/consonants/digits/punctuation/space/`''` → literal
  `'`.
* **G. Vowel composition** — `any()`/`index()`: c6→o1/o2/o3/o4/o7,
  c3→o5, c2nl→o8, c2lab→lab forms, clabwi→labwie (both vowel
  cases).
* **H. Fallbacks** — `any(fidel)` + vowel → `context` +
  standalone vowel; `any(fidel)` + `any(conskeys)` → `context
  index(consout, 2)`.
* **I. Bare single keys** — 29 single-char family keys, 13
  capital aliases, 10 vowel keys (incl. `E` → ኤ), single-char
  punctuation except `?`, `#` → `dk(num)` (see §2.2).

The identity digraph `ch` (output ች == context ች) uses a
deadkey `dk_ch` with vowel rules + fallbacks: a plain rule could
not distinguish the digraph's own `h` from the next syllable's
(`chh` must give ችህ, not ቸ). Every other digraph's output
differs from its context, so the changed character carries the
state.

### 2.1 kmc hint fix (deadkey fallback stores)

The first compile succeeded but reported 32 hints KM020AE
(HINT_UnreachableRule): the `any(vowels)` w-deadkey fallback
rules were shadowed by the specific `a`/`e`/`u`/`i` rules (same
context, overlapping key). Fix: the fallback vowel stores now
exclude keys the specific rules cover (`vowelsnoa` for plain
families, `vowelso` for labialised families). The same overlap
later appeared for the number-anchor punctuation fallbacks and
was fixed the same way (`punctkeysnohash`/`punctoutnohash` —
punctuation without `#`, because the explicit `dk(num) + "#"`
rules cover `#` first). After both fixes the compile is clean
(see §2.3).

### 2.2 Ethiopic numerals and the `dk(num)` anchor

Numbers are anchored by an invisible deadkey `dk(num)`: `#`
outputs only `dk(num)`; the first digit replaces it with the
fidel while keeping the anchor in front (`dk(num) + "1" >
dk(num) "፩"`), and each following digit replaces the numeral so
far (`dk(num) "፩" + "2" > dk(num) "፲፪"`). Append rules cover
every number 1–999 × digit 0–9 (results up to 9999) plus the
powers-of-ten chain up to 10⁸.

The anchor exists because of a real bug the test simulator
caught: without it, a shorter rule matches the *tail* of a
longer number — typing `#12345`, the 234-rule fired inside
12345 and produced `፲፳፫፻፵፭` (which reads as 3345, not
12345). With the anchor, every numeral rule's context starts
at the number's first digit, so no shorter rule can match a
longer number's tail; a 5th digit simply has no rule and stays
Western (`#12345` → `፲፪፻፴፬5`). Leading zeros collapse like
the engine (`#05` → `፭`, `#0012` → `፲፪`) because `0` after
the anchor stays a Western `0` until a non-zero digit or a
boundary resolves it. A lone `#` resolves through the `dk(num)`
boundary rules (space, letters, punctuation, apostrophe);
`##` → literal `#`.

### 2.3 kmc compile (manual, Dec 5, 2026)

`kmc` 18.0.255 (`@keymanapp/kmc`, installed in `/tmp/kmc-test`,
not in the repo) compiled the generated file with **zero
hints/warnings**: `info KM05002 Building`, `info KM05006 built
successfully`, output `.kmx` 642,994 bytes. The compile is not
part of the test suite (it needs Node/npm); the suite checks the
source structurally and simulates the rules instead (§8).
No `.kmp` package was produced: building a signed distributable
package needs Keyman Developer on Windows and is NOT done here
(see §10).

### 2.4 What the `.kmn` does NOT do

* No `.kmp` package, no `.kvks` on-screen keyboard.
* 5+-digit numerals are not fully converted (covered prefix +
  Western digits remain — §2.2).
* A bare `#` followed by Enter/Tab/arrows loses the `#`
  (deadkey drop). In practice the `#` appears as soon as any
  character key follows.
* Backspace inside a numeral, then more digits, diverges from
  the engine (the engine keeps the Western digit string; the
  `.kmn` only has the Ethiopic form) — delete the whole number
  and retype it.

## 3. System tray

`engine/windows/system_tray.py`: `QSystemTrayIcon` with a
drawn blue-square / white-"G" icon (no icon file needed;
`resources/icons/` is empty). `GeezFlowTray` signals:
`open_requested`, `quick_typing_requested`,
`voice_typing_requested`, `keyboard_toggle_requested`,
`language_switch_requested`, `settings_requested`,
`exit_requested`. Right-click menu: Open GeezFlow, Quick Typing,
Voice Typing, Show/Hide On-Screen Keyboard (checkable),
Switch Language (label follows the current layout), Settings,
Exit. Clicking the tray icon (Trigger or DoubleClick) restores
the window. Closing the main window hides to tray when the tray
is enabled (Settings toggle, default on); with the tray disabled
the window closes for real. Every menu item performs its real
action — nothing is a placeholder.

Headless note: `QSystemTrayIcon.isSystemTrayAvailable()` is
False on this offscreen Linux machine, but after `show()` the
tray reports `is_visible` True, so close-to-tray logic is
testable headlessly; tray *visibility itself* (whether the OS
shows the icon) cannot be asserted offscreen. A harmless Qt
offscreen warning appears
(`QPlatformNativeInterface::systemTrayWindowChanged`).

## 4. Global shortcuts

`engine/windows/shortcut_manager.py`: Windows-only global
hotkeys via `ctypes.windll.user32.RegisterHotKey` /
`UnregisterHotKey` (WM_HOTKEY = 0x0312) — **not** a low-level
keyboard hook. `parse_shortcut(text)` → (modifiers, vk)
requires ≥1 modifier and exactly one key (letters/digits,
F1–F24, named keys); `format_shortcut()` /
`canonical_shortcut()` (canonical order Ctrl, Alt, Shift, Win).
Default language-switch hotkey: **Ctrl+Alt+A**, user-configurable
in Settings, stored in SQLite (`language_switch_hotkey`).
`ShortcutManager` is a `QAbstractNativeEventFilter`; the
`user32` object is injectable so tests pass a fake. On
non-Windows the module loads, `available` is False, and
`register()` returns False without touching `windll`.

**UNVERIFIED: actual hotkey firing needs Windows verification**
(§9). If the combination is already taken, registration raises
`RuntimeError` and the app logs the failure and keeps manual
switching — it never crashes.

## 5. Language switching

One shared input-language state (English / Amharic phonetic),
stored in SQLite (`keyboard_layout`), used by the editor, the
on-screen keyboard, the tray menu and the hotkey. `MainWindow.
set_input_language(layout)` validates and routes through
`_setting_changed`, which updates: the editor's physical engine
+ on-screen keyboard (+ floating keyboard), the keyboard page,
the status bar (`status_keyboard`), and the tray menu label.
`toggle_input_language()` flips English ↔ Amharic. The layout is
also changeable from Settings and from the keyboard page — all
paths converge on the same state.

## 6. Startup with Windows

`engine/windows/startup.py`: Registry Run key
`HKCU\Software\Microsoft\Windows\CurrentVersion\Run`, value name
`GeezFlow`, value = the quoted installed-exe path
(`"<exe>"`). HKCU needs no admin rights. `installed_exe_path()`
returns `sys.executable` (in the packaged app that is
`GeezFlow.exe`; from source it is the interpreter).
`set_enabled(True)` writes REG_SZ; `set_enabled(False)` deletes
the value (missing value = already absent). Settings toggle
(`startup_enabled`, default off) is disabled on non-Windows.
Platform-guarded like the shortcuts module; the real registry
write is **Windows-only and UNVERIFIED** (§9).

## 7. Physical-keyboard composition in the editor

Phase 3 leftover, closed here. `ui/editor_page.py` routes the
editor's physical key presses through a separate
`KeyboardEngine` instance (`self.physical_engine`) via an
event filter on the editor widget:

* Printable keys feed the engine; the pending syllable shows
  **inline in the text, underlined** (e.g. typing `selam`
  shows `ሰላም` with `ም` underlined), and is replaced when the
  composition completes or commits. One `QTextCursor` edit
  block per keystroke = one undo step.
* Backspace steps through pending first (one raw keystroke at a
  time), then deletes committed text.
* Escape, arrow keys and Delete flush pending first; Space /
  Enter / Tab commit the pending syllable and insert the
  boundary.
* Ctrl/Alt/Meta-modified keys are left to Qt (shortcuts keep
  working); English layout passes Latin through unchanged.
* Switching layout mid-composition flushes the pending syllable
  as normal text first.
* Undo during an unfinished composition can leave the engine
  and the inline display out of sync; the editor resyncs by
  dropping pending input when its inline display is gone
  (`_sync_pending_state`) — acceptable for Phase 4, noted as a
  limitation (§11).

One existing test changed for this (same pattern as Phase 3):
`tests/test_editor.py::test_typing_undo_redo` now switches to
the English layout before typing, preserving its undo/redo
intent — physical keys now compose in the default Amharic
layout, so `QTest.keyClicks(editor, "hello")` produces `ሀልሎ`.

## 8. Tests

* `tests/test_windows_phase4.py` — **725 tests**, all passing
  headlessly (`QT_QPA_PLATFORM=offscreen`, ~42 s):
  * **`.kmn` rule simulator**: parses the generated `.kmn`
    back (stores incl. `any()`/`index()`/`dk()`/`context`),
    expands the rules, and types the same keystroke sequences
    through it as through `KeyboardEngine`. Agreement is the
    proof the generated keyboard implements the JSON mapping.
    Covers every family × every order (incl. `wa` alias and
    both labialised spellings), digraph aliases × orders,
    capital aliases + distinct capitals, standalone vowels,
    punctuation, numbers (`#1`–`#9`, `#10`, `#12`, `#20`,
    `#25`, `#99`, `#100`, `#1000`, `#2026`, `#9999`,
    `#10000`, `#100000`, `#1000000`, `#10000000`,
    `#100000000`, `#05`, `#01`, `#0012`, `#00`, `#0a`,
    `#0:`, `#0#`, `#'`, `#:`), apostrophes, words
    (`selam`, `tena`, `amarigna`, `salam`, `selam::`).
    Direct coverage check: every fidel/punctuation/numeral
    symbol in the JSON appears as a rule output. Regeneration
    from an edited JSON changes the output; regenerating from
    the unchanged JSON is byte-identical to the shipped file.
    The documented 5+-digit gap is asserted separately
    (`#12345` → `፲፪፻፴፬5 `, `#10005` → `፲፻5 `), not as
    engine equality.
  * **Tray**: all 7 menu actions trigger the real navigation /
    state change; tray click restores a hidden window; close
    hides to tray when enabled and closes for real when
    disabled; exit emits `exit_requested` (never quits the
    test app).
  * **Shortcuts**: parsing valid/invalid strings, canonical
    round-trip, fake-user32 registration table (re-register
    replaces the callback without a new `RegisterHotKey`,
    unknown id → False), refused registration → `RuntimeError`,
    platform guard on Linux.
  * **Startup**: exact Run-key value construction, fake-winreg
    toggle (write → enabled → delete → disabled), platform
    guard on Linux.
  * **Language switching**: propagation to DB, editor engines,
    keyboard page, status bar, tray label; toggle both ways;
    unknown layout rejected; Settings/keyboard-page selectors
    sync the physical engine.
  * **Editor physical composition** (QTest): `selam` →
    `ሰላም` with pending display, Space commits, Backspace
    steps (`ሰላም` → `ሰላ` → `ሰ` → ``), pending stepping
    (`li` → `ሊ` → `ል` → ``), Escape/arrows flush, Shift+S
    → `ጸ`, `selam::` → `ሰላም።`, `#12` + Space → `፲፪ `,
    English passthrough, layout-switch flush.
* Full suite after Phase 4: **1,407 passed**
  (682 pre-existing + 725 new), 496.79 s (~8 min) on this VM.
* `tests/smoke_run.py`: **81/81** (was 60/60) — 21 new
  Phase 4 checks: Keyman file exists/validates/stable,
  hotkey parse, startup value + platform guard, tray menu
  navigation + language switch both ways, hotkey-style toggle,
  physical typing `selam` → `ሰላም` + Space commit + Backspace,
  Settings tray/startup/hotkey persistence, close hides to
  tray.
* Manual (not in the suite): `kmc` 18.0.255 compiles the
  generated `.kmn` with zero hints/warnings (§2.3).

No new dependencies. `requirements.txt` unchanged
(PySide6-Essentials 6.12.1, pytest 9.2.0, python-docx 1.1.0).

## 9. What needs Windows verification (checklist)

Nothing below has been tested on Windows. Do not claim it works
until each item is checked on a real Windows 10/11 machine:

1. **Keyman keyboard** — install Keyman for Windows (§10);
   import `keyboard_layouts/amharic/geezflow.kmn` (or build a
   `.kmp` in Keyman Developer and install that); type in **Word,
   Notepad and Chrome**: `selam` → ሰላም, `tena` → ጠና,
   `amarigna` → አማርኛ, punctuation `::` → ። and `:,` → ፣,
   numbers `#12` → ፲፪ and `#2026` → ፳፻፳፮, apostrophe
   `l'e` → ልእ, `mel'ak` → መልኣክ, `qw` spellings `qwe` → ቈ
   and `lwa` → ሏ, digraphs `she` → ሸ and `chh` → ችህ,
   capitals `Se` → ጸ. Check the deadkey-drop cases: Enter/Tab
   after `w` (e.g. `lw` + Enter) and after `'` (e.g. `l'`
   + Enter) — the pending deadkey must drop and the key must
   type normally. Check a bare `#` + Enter (known: the `#` is
   lost, §2.4).
2. **Global hotkey** — press Ctrl+Alt+A in another app: the
   language must switch (status bar + keyboard labels change).
   Change the hotkey in Settings to something else and check
   the new one fires and the old one stops. Try a combination
   already taken by another app: GeezFlow must stay usable and
   keep manual switching.
3. **System tray** — the icon appears in the Windows tray;
   right-click menu shows all 7 items with correct labels;
   clicking the icon restores a hidden window; closing the main
   window hides to tray; Exit quits; the tray survives a
   Windows Explorer restart (icon reappears).
4. **Startup** — enable "Start with Windows" in Settings,
   check the `GeezFlow` value appears under
   `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`
   (Registry Editor), reboot, confirm GeezFlow starts; disable
   it and confirm the value is gone.
5. **Editor composition on a real Windows keyboard** —
   physical typing composes with the underlined pending
   syllable; Backspace steps; Escape/arrows flush; Caps Lock
   behaves like Shift; undo/redo still behave after composing.
6. **Keyman Developer `.kmp`** — open the `.kmn` in Keyman
   Developer on Windows, build the package, install the
   `.kmp`, confirm it types identically to the imported
   `.kmn`.

## 10. Using the Keyman keyboard (user steps)

1. Install **Keyman for Windows** (free) from
   https://keyman.com/downloads — normal install, no admin
   rights needed for a per-user install.
2. In Keyman Configuration, choose **Install Keyboard** and
   select `keyboard_layouts/amharic/geezflow.kmn` from the
   GeezFlow folder. (Or open the `.kmn` in Keyman Developer
   on Windows and build a `.kmp` package first — producing a
   signed distributable `.kmp` needs Keyman Developer on
   Windows and is **not** done here.)
3. Select the "GeezFlow Amharic Phonetic" keyboard in Keyman
   (language: Amharic). Type in any app: `selam` gives ሰላም,
   `#12` gives ፲፪, `::` gives ።.
4. The keyboard is generated from the same
   `keyboard_layouts/amharic/phonetic.json` the in-app engine
   uses. If you edit the JSON, regenerate with
   `python -m engine.windows.keyman_export` and re-import.

## 11. Known limitations

* Everything in §9 is unverified on Windows.
* 5+-digit Ethiopic numerals are not fully converted by the
  `.kmn` (§2.2); the in-app engine converts up to 99,999,999.
* Bare `#` + Enter/Tab/arrows loses the `#`; backspace inside
  a numeral then more digits diverges (§2.4).
* Undo during an unfinished physical composition resyncs by
  dropping the pending input (§7).
* The global hotkey fires only while GeezFlow is running; it
  is not a system service.
* Startup points at `sys.executable` — from source that is the
  Python interpreter, not a GeezFlow shortcut; the packaged
  app (Phase 9) will point at `GeezFlow.exe`.
* Tray visibility itself cannot be asserted offscreen (§3).

## 12. Files

Created:

* `engine/windows/keyman_export.py` — `.kmn` generator +
  `validate_keyman_source()` + CLI
  (`python -m engine.windows.keyman_export`).
* `engine/windows/system_tray.py` — tray icon + menu.
* `engine/windows/shortcut_manager.py` — `RegisterHotKey`
  hotkeys, parsing, platform guard.
* `engine/windows/startup.py` — Registry Run key, platform
  guard.
* `keyboard_layouts/amharic/geezflow.kmn` — generated keyboard
  (10,554 lines; regenerate, don't hand-edit).
* `tests/test_windows_phase4.py` — 725 tests (incl. the
  `.kmn` rule simulator).
* `docs/phase4.md` — this file.

Modified:

* `ui/main_window.py` — tray + hotkey setup, `set_input_language`
  / `toggle_input_language`, close-to-tray, settings routing.
* `ui/editor_page.py` — physical-keyboard composition
  (event filter, underlined pending display, backspace/flush),
  `keyboard_visibility_changed` signal.
* `ui/settings_page.py` — tray / startup / language-hotkey rows.
* `ui/keyboard_page.py` — note updated to the Keyman status
  (system-wide typing via Keyman, UNVERIFIED on Windows).
* `app/configuration.py` — defaults `tray_enabled="true"`,
  `startup_enabled="false"`,
  `language_switch_hotkey="Ctrl+Alt+A"`.
* `ui/i18n.py` — new strings for the three Settings rows.
* `tests/test_editor.py` — one test updated (English layout
  before typing; see §7).
* `tests/smoke_run.py` — 21 new Phase 4 checks (60 → 81).
* `docs/build-progress.md`, `README.md` — Phase 4 entries.
* `THIRD_PARTY_NOTICES.md` — Keyman row (MIT; not bundled —
  the user installs Keyman separately).

Not changed: `requirements.txt` (no new dependencies),
`engine/keyboard/engine.py` (no engine API change).
