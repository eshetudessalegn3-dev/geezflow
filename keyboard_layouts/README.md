# GeezFlow keyboard layouts

Amharic phonetic layouts (GFF-compatible) live here as JSON:

- `amharic/` — built-in layouts. `phonetic.json` is the Phase 3
  layout and the **single source of truth** the engine loads:
  33 consonant families (orders + labialised forms), digraph and
  capital aliases, standalone vowels, Ethiopic punctuation and
  Ethiopic numeral symbols. Edit it and the engine follows — no code
  change needed. See `docs/phase3.md` for the full table, the
  apostrophe/backspace/commit rules, and the sources (GFF/Keyman
  first). If the file is missing or broken the engine falls back to
  an identical built-in copy.
- `custom/` — user-created layouts (not loaded yet; a future phase
  can let the user pick a layout file from here).

The engine uses longest-match parsing with a pending-input buffer
(see the product spec, section 8, and `docs/phase3.md`).
