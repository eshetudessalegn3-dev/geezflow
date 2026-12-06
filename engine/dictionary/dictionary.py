"""Personal dictionary engine (Phase 7).

SQLite-backed, via :class:`database.database.Database`. The dictionary
starts EMPTY — there is no built-in Amharic wordlist anywhere in
GeezFlow; it grows only from the user's own entries. The UI says so in
its empty state, and so do the docs.

Entry types (see ``ENTRY_TYPES`` in ``database/database.py``):

* ``word`` — a custom word the user wants suggested while typing.
* ``name`` — a personal name (people, places, channels).
* ``term`` — a technical term.
* ``expression`` — a frequently used expression / phrase.
* ``abbreviation`` — a short form -> full expansion (``expansion``
  holds the full text that will be inserted).
* ``correction`` — a transcription-correction rule: ``term`` is the
  wrong form the ASR keeps producing, ``expansion`` is the correct
  form.

The hard rule of this phase, enforced by design everywhere the engine
is used:

* **Corrections are NEVER applied silently.** This module only ever
  *finds* matches and *proposes* them. The editor's autocorrect is
  opt-in (Settings, default OFF) and even then only applies the
  user's own correction rules, one word at a time, as a single undo
  step — Ctrl+Z restores the original text immediately. The
  transcription workspace only lists suggestions for the user to
  accept or reject one by one, and keeps the pre-correction text so
  it can be restored.

Matching rules (kept deliberately simple and honest):

* Prefix suggestions are case-insensitive for Latin script
  (``"Sel"`` matches ``"selam"`` and ``"Selam"``); Ethiopic script
  has no case, so matching there is exact.
* Abbreviations match exactly (case-insensitive for Latin) on the
  whole current word — a prefix of an abbreviation is not expanded.
* Correction matching is whole-word, case-insensitive for Latin,
  exact for Ethiopic; the replacement keeps the original word's
  capitalisation for Latin (``"Teh"`` -> ``"The"``) only when the
  stored correct form is all-lowercase — otherwise the stored form
  is used verbatim.
"""

from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass
from pathlib import Path

from database.database import ENTRY_TYPES

__all__ = [
    "ENTRY_TYPES",
    "ENTRY_TYPE_LABELS",
    "PersonalDictionary",
    "find_correction_suggestions",
    "export_dictionary",
    "import_dictionary",
]

ENTRY_TYPE_LABELS = {
    "word": "Custom word",
    "name": "Personal name",
    "term": "Technical term",
    "expression": "Frequently used expression",
    "abbreviation": "Abbreviation",
    "correction": "Transcription correction",
}


def _fold(text: str) -> str:
    """Case-fold for matching: Latin lowercases, Ethiopic is unchanged."""
    return text.casefold()


@dataclass
class CorrectionSuggestion:
    """One proposed correction: a word in a text that matches one of
    the user's correction rules. Nothing is changed until the user
    accepts it."""

    wrong: str            # the word as it appears in the text
    correct: str          # the corrected form (capitalisation-adjusted)
    start: int            # offset of the word in the text
    end: int              # end offset (exclusive)
    context: str          # surrounding text, for display


class PersonalDictionary:
    """The user's own vocabulary, stored in the ``dictionary`` table.

    Every method reads the database fresh, so the editor, the
    dictionary page and the transcription workspace can never see
    stale entries after an edit elsewhere.
    """

    def __init__(self, db):
        self.db = db

    # -- CRUD (thin wrappers over the database) ----------------------
    def add(self, term: str, entry_type: str, expansion: str = "",
            note: str = "") -> int:
        return self.db.add_dictionary_entry(term, entry_type, expansion, note)

    def get(self, entry_id: int) -> dict | None:
        return self.db.get_dictionary_entry(entry_id)

    def update(self, entry_id: int, term: str | None = None,
               entry_type: str | None = None, expansion: str | None = None,
               note: str | None = None) -> bool:
        return self.db.update_dictionary_entry(
            entry_id, term=term, entry_type=entry_type,
            expansion=expansion, note=note)

    def delete(self, entry_id: int) -> bool:
        return self.db.delete_dictionary_entry(entry_id)

    def list(self, entry_type: str | None = None, query: str = "",
             limit: int = 500) -> list[dict]:
        return self.db.list_dictionary_entries(entry_type, query, limit)

    def search(self, query: str, limit: int = 500) -> list[dict]:
        return self.db.list_dictionary_entries(None, query, limit)

    def count(self) -> int:
        return self.db.count_dictionary_entries()

    # -- suggestions ---------------------------------------------------
    def suggestions_for(self, prefix: str, limit: int = 8) -> list[dict]:
        """Entries whose term starts with ``prefix`` (case-insensitive
        for Latin). Abbreviations whose term equals the prefix exactly
        come first, so an expansion is offered before plain
        completions. Returns entry dicts, most recently added first
        within each group."""
        prefix = (prefix or "").strip()
        if not prefix:
            return []
        folded = _fold(prefix)
        entries = self.db.list_dictionary_entries(limit=1000)
        exact_abbr = []
        starts = []
        for entry in entries:
            term_folded = _fold(entry["term"])
            if (entry["entry_type"] == "abbreviation"
                    and term_folded == folded):
                exact_abbr.append(entry)
            elif term_folded.startswith(folded):
                starts.append(entry)
        # Alphabetical (case-insensitive) within each group, so the
        # popup order is stable regardless of insertion order.
        starts.sort(key=lambda e: _fold(e["term"]))
        return (exact_abbr + starts)[:limit]

    def abbreviation_expansion(self, word: str) -> str | None:
        """The expansion for an abbreviation matching ``word`` exactly
        (case-insensitive for Latin), or None. This is what the editor
        inserts when the user explicitly accepts the suggestion."""
        word = (word or "").strip()
        if not word:
            return None
        folded = _fold(word)
        for entry in self.db.list_dictionary_entries(
                "abbreviation", limit=1000):
            if _fold(entry["term"]) == folded and entry["expansion"]:
                return entry["expansion"]
        return None

    def corrections(self) -> list[dict]:
        """All correction rules (wrong form -> correct form)."""
        return self.db.list_dictionary_entries("correction", limit=1000)

    def correct_word(self, word: str) -> str | None:
        """The corrected form for ``word`` under the user's correction
        rules (whole-word match), or None when no rule matches.
        Capitalisation: a title-case Latin word (``"Teh"``) gets a
        capitalised correction when the stored correct form is
        all-lowercase; an all-caps word (``"TEH"``) keeps the stored
        form as-is."""
        word = (word or "").strip()
        if not word:
            return None
        folded = _fold(word)
        for rule in self.corrections():
            if _fold(rule["term"]) == folded and rule["expansion"]:
                correct = rule["expansion"]
                if (len(word) > 1 and word[:1].isupper()
                        and word[1:].islower()
                        and correct[:1].islower() and correct.islower()):
                    return correct[:1].upper() + correct[1:]
                return correct
        return None


_WORD_RE = re.compile(r"[^\W\d_]+", re.UNICODE)


def _word_spans(text: str) -> list[tuple[int, int, str]]:
    """(start, end, word) for every word in ``text`` (letters only,
    Unicode-aware, so Ethiopic words are found too)."""
    return [(m.start(), m.end(), m.group(0))
            for m in _WORD_RE.finditer(text)]


def find_correction_suggestions(text: str, dictionary: PersonalDictionary,
                                ) -> list[CorrectionSuggestion]:
    """Scan ``text`` for words matching the user's correction rules.

    Returns one suggestion per matching word, in text order, with the
    surrounding context for display. This function only *finds* —
    it never changes the text.
    """
    rules = dictionary.corrections()
    if not rules or not text:
        return []
    by_folded = {}
    for rule in rules:
        if rule["expansion"]:
            by_folded.setdefault(_fold(rule["term"]), rule["expansion"])
    suggestions = []
    for start, end, word in _word_spans(text):
        correct = by_folded.get(_fold(word))
        if correct is None or _fold(word) == _fold(correct):
            continue
        adjusted = correct
        if (len(word) > 1 and word[:1].isupper() and word[1:].islower()
                and correct[:1].islower() and correct.islower()):
            adjusted = correct[:1].upper() + correct[1:]
        ctx_start = max(0, start - 30)
        ctx_end = min(len(text), end + 30)
        context = text[ctx_start:ctx_end]
        if ctx_start > 0:
            context = "…" + context
        if ctx_end < len(text):
            context = context + "…"
        suggestions.append(CorrectionSuggestion(
            wrong=word, correct=adjusted, start=start, end=end,
            context=context))
    return suggestions


# -- import / export -----------------------------------------------------

def _entry_to_record(entry: dict) -> dict:
    return {
        "term": entry["term"],
        "type": entry["entry_type"],
        "expansion": entry.get("expansion", "") or "",
        "note": entry.get("note", "") or "",
    }


def export_dictionary(dictionary: PersonalDictionary, path: str | Path,
                      fmt: str = "json") -> Path:
    """Write all entries to ``path`` as JSON (default) or CSV.
    JSON is the lossless round-trip format; CSV carries the same four
    columns. Returns the path written."""
    path = Path(path)
    entries = dictionary.list(limit=10000)
    records = [_entry_to_record(e) for e in entries]
    if fmt == "json":
        path.write_text(
            json.dumps(records, ensure_ascii=False, indent=2),
            encoding="utf-8")
    elif fmt == "csv":
        with path.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(
                fh, fieldnames=["term", "type", "expansion", "note"])
            writer.writeheader()
            writer.writerows(records)
    else:
        raise ValueError(f"Unknown export format: {fmt!r} (json or csv)")
    return path


def import_dictionary(dictionary: PersonalDictionary, path: str | Path,
                      fmt: str | None = None) -> dict:
    """Read entries from a JSON or CSV file produced by
    :func:`export_dictionary` (or hand-written in the same shape) and
    add them to the dictionary.

    Returns ``{"imported": n, "skipped": m, "errors": [...]}``.
    A row is skipped (counted, not fatal) when its term is empty, its
    type is unknown, or an identical term+type already exists — the
    import never creates duplicates and never overwrites existing
    entries. Malformed rows are reported in ``errors`` and the rest
    of the file still imports.
    """
    path = Path(path)
    if fmt is None:
        fmt = "json" if path.suffix.lower() == ".json" else "csv"
    if fmt == "json":
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            raise ValueError("Dictionary JSON must be a list of entries.")
        records = raw
    elif fmt == "csv":
        with path.open("r", encoding="utf-8", newline="") as fh:
            records = list(csv.DictReader(fh))
    else:
        raise ValueError(f"Unknown import format: {fmt!r} (json or csv)")
    existing = {(e["term"], e["entry_type"]) for e in dictionary.list(limit=10000)}
    imported = 0
    skipped = 0
    errors: list[str] = []
    for i, rec in enumerate(records):
        try:
            if not isinstance(rec, dict):
                raise ValueError("entry is not an object")
            term = str(rec.get("term") or "").strip()
            entry_type = str(rec.get("type") or "word").strip()
            expansion = str(rec.get("expansion") or "").strip()
            note = str(rec.get("note") or "").strip()
            if not term:
                skipped += 1
                continue
            if entry_type not in ENTRY_TYPES:
                errors.append(f"row {i + 1}: unknown type {entry_type!r}")
                skipped += 1
                continue
            if (term, entry_type) in existing:
                skipped += 1
                continue
            dictionary.add(term, entry_type, expansion, note)
            existing.add((term, entry_type))
            imported += 1
        except Exception as exc:  # keep importing the rest of the file
            errors.append(f"row {i + 1}: {exc}")
            skipped += 1
    return {"imported": imported, "skipped": skipped, "errors": errors}
