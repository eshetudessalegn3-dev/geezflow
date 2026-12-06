"""GeezFlow local database (SQLite).

Tables (Phase 1):
  settings       key/value store for user preferences; survives restarts.
  documents      scaffold for the document manager (Phase 2).
  transcriptions scaffold for the transcription workspace (Phase 6).
  activity       real event log shown on the History page and dashboard.

No document content or audio is ever sent anywhere; the database is a
local file under the OS app-data directory.
"""

import sqlite3
from datetime import datetime, timezone
from pathlib import Path


# Phase 7 dictionary entry types (see engine/dictionary/dictionary.py).
ENTRY_TYPES = (
    "word", "name", "term", "expression", "abbreviation", "correction",
)


SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    content TEXT NOT NULL DEFAULT '',
    workspace TEXT NOT NULL DEFAULT 'quick_typing',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS transcriptions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    source_path TEXT NOT NULL DEFAULT '',
    transcript TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- Phase 6: one row per chunk of a long-form transcription project.
-- status: pending | running | done | failed. segments_json holds the
-- chunk's segments [{"start","end","text"}] with ABSOLUTE timestamps;
-- error holds the failure message for a failed chunk (never silently
-- dropped — a failed chunk keeps its time range on record).
CREATE TABLE IF NOT EXISTS transcription_chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    transcription_id INTEGER NOT NULL REFERENCES transcriptions(id),
    chunk_index INTEGER NOT NULL,
    start_sec REAL NOT NULL,
    end_sec REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    segments_json TEXT NOT NULL DEFAULT '[]',
    error TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    UNIQUE(transcription_id, chunk_index)
);

CREATE TABLE IF NOT EXISTS activity (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

-- Phase 7: personal dictionary. Starts EMPTY — there is no built-in
-- Amharic wordlist; it grows only from the user's own entries.
-- entry_type: word | name | term | expression | abbreviation | correction
-- term: the word / name / short form / wrong form.
-- expansion: for abbreviations the full expansion; for corrections the
-- correct form; empty for the other types.
-- note: optional free text. created_at: ISO timestamp of the entry.
CREATE TABLE IF NOT EXISTS dictionary (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    term TEXT NOT NULL,
    entry_type TEXT NOT NULL DEFAULT 'word',
    expansion TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
"""


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.path))
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA)
        self._migrate_transcriptions()
        self._migrate_transcriptions_phase7()
        self._conn.commit()

    def _migrate_transcriptions(self) -> None:
        """Phase 6 columns on transcriptions (added to databases that
        were created before Phase 6 — CREATE TABLE IF NOT EXISTS
        cannot add columns to an existing table)."""
        existing = {
            row["name"]
            for row in self._conn.execute(
                "PRAGMA table_info(transcriptions)").fetchall()
        }
        for column, ddl in (
            ("duration", "REAL NOT NULL DEFAULT 0"),
            ("format", "TEXT NOT NULL DEFAULT ''"),
            ("language", "TEXT NOT NULL DEFAULT ''"),
            ("chunk_seconds", "REAL NOT NULL DEFAULT 30"),
            ("overlap_seconds", "REAL NOT NULL DEFAULT 5"),
        ):
            if column not in existing:
                self._conn.execute(
                    f"ALTER TABLE transcriptions ADD COLUMN {column} {ddl}")

    def _migrate_transcriptions_phase7(self) -> None:
        """Phase 7 column on transcriptions: the pre-correction text
        of a transcript, kept so dictionary corrections applied to a
        transcript can be restored (see ui/transcription.py)."""
        existing = {
            row["name"]
            for row in self._conn.execute(
                "PRAGMA table_info(transcriptions)").fetchall()
        }
        if "pre_correction_transcript" not in existing:
            self._conn.execute(
                "ALTER TABLE transcriptions ADD COLUMN"
                " pre_correction_transcript TEXT NOT NULL DEFAULT ''")

    def close(self):
        self._conn.close()

    # -- settings -----------------------------------------------------
    def get_setting(self, key: str, default: str | None = None) -> str | None:
        row = self._conn.execute(
            "SELECT value FROM settings WHERE key = ?", (key,)
        ).fetchone()
        return row["value"] if row else default

    def set_setting(self, key: str, value: str) -> None:
        self._conn.execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        self._conn.commit()

    def get_all_settings(self) -> dict[str, str]:
        rows = self._conn.execute("SELECT key, value FROM settings").fetchall()
        return {row["key"]: row["value"] for row in rows}

    # -- documents (scaffold, Phase 2 fills in the UI) ----------------
    def create_document(self, title: str, content: str = "",
                        workspace: str = "quick_typing") -> int:
        now = _utcnow()
        cur = self._conn.execute(
            "INSERT INTO documents(title, content, workspace, created_at, updated_at)"
            " VALUES(?, ?, ?, ?, ?)",
            (title, content, workspace, now, now),
        )
        self._conn.commit()
        return cur.lastrowid

    def list_documents(self, limit: int = 10,
                       workspace: str | None = None) -> list[dict]:
        if workspace:
            rows = self._conn.execute(
                "SELECT id, title, workspace, created_at, updated_at"
                " FROM documents WHERE workspace = ?"
                " ORDER BY updated_at DESC LIMIT ?",
                (workspace, limit),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT id, title, workspace, created_at, updated_at FROM documents"
                " ORDER BY updated_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_document(self, doc_id: int) -> dict | None:
        row = self._conn.execute(
            "SELECT * FROM documents WHERE id = ?", (doc_id,)
        ).fetchone()
        return dict(row) if row else None

    def update_document(self, doc_id: int, title: str | None = None,
                        content: str | None = None) -> bool:
        """Update a document's title and/or content; returns False if missing.

        Always refreshes updated_at, so an autosaved draft sorts as the
        most recent document and shows up in the document manager.
        """
        doc = self.get_document(doc_id)
        if doc is None:
            return False
        new_title = doc["title"] if title is None else title
        new_content = doc["content"] if content is None else content
        self._conn.execute(
            "UPDATE documents SET title = ?, content = ?, updated_at = ?"
            " WHERE id = ?",
            (new_title, new_content, _utcnow(), doc_id),
        )
        self._conn.commit()
        return True

    def rename_document(self, doc_id: int, new_title: str) -> bool:
        return self.update_document(doc_id, title=new_title)

    def search_documents(self, query: str, limit: int = 50) -> list[dict]:
        """Search documents by title or content (case-insensitive LIKE).

        An empty query returns the same list as list_documents().
        """
        query = (query or "").strip()
        if not query:
            return self.list_documents(limit=limit)
        like = f"%{query}%"
        rows = self._conn.execute(
            "SELECT id, title, workspace, created_at, updated_at FROM documents"
            " WHERE title LIKE ? OR content LIKE ?"
            " ORDER BY updated_at DESC LIMIT ?",
            (like, like, limit),
        ).fetchall()
        return [dict(r) for r in rows]

    def delete_document(self, doc_id: int) -> None:
        self._conn.execute("DELETE FROM documents WHERE id = ?", (doc_id,))
        self._conn.commit()

    # -- transcriptions (scaffold, Phase 6 fills in the UI) -----------
    def create_transcription(self, title: str, source_path: str = "",
                             transcript: str = "", model: str = "",
                             status: str = "done") -> int:
        """Save a transcription row (Phase 5 voice typing writes here;
        Phase 6 long-form transcription will use the same table)."""
        now = _utcnow()
        cur = self._conn.execute(
            "INSERT INTO transcriptions(title, source_path, transcript, model,"
            " status, created_at, updated_at) VALUES(?, ?, ?, ?, ?, ?, ?)",
            (title, source_path, transcript, model, status, now, now),
        )
        self._conn.commit()
        return cur.lastrowid

    def get_transcription(self, transcription_id: int) -> dict | None:
        row = self._conn.execute(
            "SELECT * FROM transcriptions WHERE id = ?",
            (transcription_id,),
        ).fetchone()
        return dict(row) if row else None

    def list_transcriptions(self, limit: int = 10) -> list[dict]:
        rows = self._conn.execute(
            "SELECT id, title, source_path, model, status, created_at, updated_at"
            " FROM transcriptions ORDER BY updated_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]

    # -- transcription projects (Phase 6 long-form) -------------------
    def create_transcription_project(
            self, title: str, source_path: str = "", audio_format: str = "",
            duration: float = 0.0, language: str = "am", model: str = "",
            chunk_seconds: float = 30.0, overlap_seconds: float = 5.0,
            status: str = "pending") -> int:
        """Create a long-form transcription project row and return its id.

        Chunk rows are created separately by save_chunk_state() as the
        pipeline plans / finishes them.
        """
        now = _utcnow()
        cur = self._conn.execute(
            "INSERT INTO transcriptions(title, source_path, transcript, model,"
            " status, created_at, updated_at, duration, format, language,"
            " chunk_seconds, overlap_seconds) VALUES(?, ?, '', ?, ?, ?, ?,"
            " ?, ?, ?, ?, ?)",
            (title, source_path, model, status, now, now, float(duration),
             audio_format, language, float(chunk_seconds),
             float(overlap_seconds)),
        )
        self._conn.commit()
        return cur.lastrowid

    def get_transcription_project(self, transcription_id: int) -> dict | None:
        """Full project row (all columns), or None."""
        row = self._conn.execute(
            "SELECT * FROM transcriptions WHERE id = ?",
            (transcription_id,),
        ).fetchone()
        return dict(row) if row else None

    def update_transcription_project(
            self, transcription_id: int, transcript: str | None = None,
            status: str | None = None, model: str | None = None) -> bool:
        """Update a project's transcript text and/or status (and model).

        Always refreshes updated_at. Returns False when the id is unknown.
        """
        row = self.get_transcription_project(transcription_id)
        if row is None:
            return False
        self._conn.execute(
            "UPDATE transcriptions SET transcript = ?, status = ?,"
            " model = ?, updated_at = ? WHERE id = ?",
            (row["transcript"] if transcript is None else transcript,
             row["status"] if status is None else status,
             row["model"] if model is None else model,
             _utcnow(), transcription_id),
        )
        self._conn.commit()
        return True

    def delete_transcription(self, transcription_id: int) -> None:
        """Delete a project and its chunk rows."""
        self._conn.execute(
            "DELETE FROM transcription_chunks WHERE transcription_id = ?",
            (transcription_id,))
        self._conn.execute(
            "DELETE FROM transcriptions WHERE id = ?", (transcription_id,))
        self._conn.commit()

    def save_chunk_state(self, transcription_id: int, chunk_index: int,
                         start_sec: float, end_sec: float, status: str,
                         segments: list | None = None,
                         error: str = "") -> None:
        """Upsert one chunk's state. Called as chunks finish (or fail),
        so an interrupted run can resume from the first unfinished chunk.

        ``segments`` is a list of {"start","end","text"} dicts with
        absolute timestamps; stored as JSON. A failed chunk keeps its
        time range and its error — it is never silently dropped.
        """
        import json

        segments_json = json.dumps(segments or [], ensure_ascii=False)
        self._conn.execute(
            "INSERT INTO transcription_chunks(transcription_id, chunk_index,"
            " start_sec, end_sec, status, segments_json, error, updated_at)"
            " VALUES(?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(transcription_id, chunk_index) DO UPDATE SET"
            " start_sec = excluded.start_sec, end_sec = excluded.end_sec,"
            " status = excluded.status,"
            " segments_json = excluded.segments_json,"
            " error = excluded.error, updated_at = excluded.updated_at",
            (transcription_id, chunk_index, float(start_sec),
             float(end_sec), status, segments_json, error, _utcnow()),
        )
        self._conn.commit()

    def get_chunk_states(self, transcription_id: int) -> list[dict]:
        """All chunk rows for a project, in chunk order. Each row's
        ``segments`` key is the parsed list of segment dicts."""
        import json

        rows = self._conn.execute(
            "SELECT * FROM transcription_chunks WHERE transcription_id = ?"
            " ORDER BY chunk_index",
            (transcription_id,),
        ).fetchall()
        out = []
        for row in rows:
            d = dict(row)
            try:
                d["segments"] = json.loads(d.get("segments_json") or "[]")
            except Exception:
                d["segments"] = []
            out.append(d)
        return out

    # -- personal dictionary (Phase 7) --------------------------------
    def add_dictionary_entry(self, term: str, entry_type: str,
                             expansion: str = "", note: str = "") -> int:
        """Add one dictionary entry; returns its id. Empty terms are
        rejected (ValueError) — the dictionary never holds blank rows."""
        term = (term or "").strip()
        if not term:
            raise ValueError("Dictionary term must not be empty.")
        if entry_type not in ENTRY_TYPES:
            raise ValueError(f"Unknown dictionary entry type: {entry_type!r}")
        cur = self._conn.execute(
            "INSERT INTO dictionary(term, entry_type, expansion, note,"
            " created_at) VALUES(?, ?, ?, ?, ?)",
            (term, entry_type, (expansion or "").strip(),
             (note or "").strip(), _utcnow()),
        )
        self._conn.commit()
        return cur.lastrowid

    def get_dictionary_entry(self, entry_id: int) -> dict | None:
        row = self._conn.execute(
            "SELECT * FROM dictionary WHERE id = ?", (entry_id,)
        ).fetchone()
        return dict(row) if row else None

    def update_dictionary_entry(
            self, entry_id: int, term: str | None = None,
            entry_type: str | None = None, expansion: str | None = None,
            note: str | None = None) -> bool:
        """Update an entry's fields; returns False when the id is unknown."""
        entry = self.get_dictionary_entry(entry_id)
        if entry is None:
            return False
        new_term = entry["term"] if term is None else term.strip()
        if not new_term:
            raise ValueError("Dictionary term must not be empty.")
        new_type = entry["entry_type"] if entry_type is None else entry_type
        if new_type not in ENTRY_TYPES:
            raise ValueError(f"Unknown dictionary entry type: {new_type!r}")
        self._conn.execute(
            "UPDATE dictionary SET term = ?, entry_type = ?,"
            " expansion = ?, note = ? WHERE id = ?",
            (new_term, new_type,
             entry["expansion"] if expansion is None else expansion.strip(),
             entry["note"] if note is None else note.strip(), entry_id),
        )
        self._conn.commit()
        return True

    def delete_dictionary_entry(self, entry_id: int) -> bool:
        """Delete an entry; returns False when the id was unknown."""
        if self.get_dictionary_entry(entry_id) is None:
            return False
        self._conn.execute("DELETE FROM dictionary WHERE id = ?",
                           (entry_id,))
        self._conn.commit()
        return True

    def list_dictionary_entries(self, entry_type: str | None = None,
                                query: str = "", limit: int = 500
                                ) -> list[dict]:
        """All entries, optionally filtered by type and/or a search
        query (matches term, expansion or note, case-insensitive).
        Newest first."""
        sql = "SELECT * FROM dictionary"
        params: list = []
        clauses = []
        if entry_type:
            clauses.append("entry_type = ?")
            params.append(entry_type)
        query = (query or "").strip()
        if query:
            like = f"%{query}%"
            clauses.append("(term LIKE ? OR expansion LIKE ? OR note LIKE ?)")
            params.extend([like, like, like])
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        rows = self._conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def count_dictionary_entries(self) -> int:
        row = self._conn.execute(
            "SELECT COUNT(*) AS n FROM dictionary").fetchone()
        return int(row["n"])

    # -- pre-correction transcript (Phase 7) ---------------------------
    def set_pre_correction_transcript(self, transcription_id: int,
                                      text: str) -> bool:
        """Store the transcript text as it was before any dictionary
        correction was applied. Returns False when the id is unknown."""
        if self.get_transcription_project(transcription_id) is None:
            return False
        self._conn.execute(
            "UPDATE transcriptions SET pre_correction_transcript = ?,"
            " updated_at = ? WHERE id = ?",
            (text, _utcnow(), transcription_id),
        )
        self._conn.commit()
        return True

    # -- activity log --------------------------------------------------
    def log_activity(self, event: str, detail: str = "") -> None:
        self._conn.execute(
            "INSERT INTO activity(event, detail, created_at) VALUES(?, ?, ?)",
            (event, detail, _utcnow()),
        )
        self._conn.commit()

    def list_activity(self, limit: int = 50) -> list[dict]:
        rows = self._conn.execute(
            "SELECT event, detail, created_at FROM activity"
            " ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]
