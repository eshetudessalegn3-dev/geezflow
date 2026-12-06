"""Personal dictionary engine (Phase 7): the user's own vocabulary.

The dictionary starts empty — there is no built-in Amharic wordlist;
it grows only from the user's entries. Corrections are never applied
silently: this package only finds and proposes them.
"""

from engine.dictionary.dictionary import (
    ENTRY_TYPE_LABELS,
    CorrectionSuggestion,
    PersonalDictionary,
    export_dictionary,
    find_correction_suggestions,
    import_dictionary,
)

__all__ = [
    "ENTRY_TYPE_LABELS",
    "CorrectionSuggestion",
    "PersonalDictionary",
    "export_dictionary",
    "find_correction_suggestions",
    "import_dictionary",
]
