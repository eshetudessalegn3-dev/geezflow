"""Transcription projects (Phase 6): the in-memory model for one
long-form transcription and its persistence in the database.

A project is one row in the ``transcriptions`` table (title, source
file, duration, format, language, model, status, full transcript
text) plus one row per chunk in ``transcription_chunks`` (time range,
status, segments JSON, error). Chunk results are saved *as they
finish* — never only at the end — so an interrupted run resumes from
the first unfinished chunk instead of starting over, and finished
chunks are never silently discarded.

Status flow: ``pending`` (imported, not started) -> ``transcribing``
-> ``done`` | ``failed`` (a chunk failed and the run was abandoned)
| ``cancelled`` (user stopped it; finished chunks kept). Reopening a
``cancelled`` / ``failed`` / ``transcribing`` project and pressing
Start resumes it; ``done`` projects open read-only for editing and
export.

The transcript text stored on the project row is always rebuilt from
the merged segments (see :func:`rebuild_transcript`), so the stored
text and the segment list can never disagree — except for user edits,
which are applied to the segments first and then rebuilt.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from database.database import Database
from engine.transcription.chunker import (
    DEFAULT_CHUNK_SECONDS,
    DEFAULT_OVERLAP_SECONDS,
    Chunk,
    merge_chunk_segments,
    plan_chunks,
)
from engine.transcription.exports import segments_to_text
from engine.voice.asr import TranscriptionSegment

PROJECT_STATUSES = (
    "pending", "transcribing", "paused", "done", "failed", "cancelled",
)
CHUNK_STATUSES = ("pending", "running", "done", "failed")


@dataclass
class ChunkState:
    index: int
    start: float
    end: float
    status: str = "pending"  # pending | running | done | failed
    segments: list[TranscriptionSegment] = field(default_factory=list)
    error: str = ""

    def to_dict(self) -> dict:
        return {
            "start": self.start, "end": self.end,
            "text": "",  # segments carry the text; kept for JSON shape
        }

    def segment_dicts(self) -> list[dict]:
        return [{"start": s.start, "end": s.end, "text": s.text}
                for s in self.segments]


@dataclass
class TranscriptionProject:
    """One long-form transcription project (in-memory + DB id)."""

    id: int | None = None
    title: str = ""
    source_path: str = ""
    audio_format: str = ""
    duration: float = 0.0
    language: str = "am"
    model: str = ""
    status: str = "pending"
    chunk_seconds: float = DEFAULT_CHUNK_SECONDS
    overlap_seconds: float = DEFAULT_OVERLAP_SECONDS
    chunks: list[ChunkState] = field(default_factory=list)

    # -- derived -------------------------------------------------------
    @property
    def total_chunks(self) -> int:
        return len(self.chunks)

    @property
    def done_chunks(self) -> int:
        return sum(1 for c in self.chunks if c.status == "done")

    @property
    def failed_chunks(self) -> list[ChunkState]:
        return [c for c in self.chunks if c.status == "failed"]

    @property
    def progress(self) -> float:
        """Fraction of chunks finished (0..1)."""
        if not self.chunks:
            return 0.0
        return self.done_chunks / len(self.chunks)

    @property
    def is_finished(self) -> bool:
        return self.status == "done"

    @property
    def can_resume(self) -> bool:
        """True when there is unfinished work worth resuming."""
        return (self.status in ("pending", "transcribing", "paused",
                                "failed", "cancelled")
                and any(c.status != "done" for c in self.chunks))

    def plan(self) -> list[Chunk]:
        return plan_chunks(self.duration, self.chunk_seconds,
                           self.overlap_seconds)

    def merged_segments(self) -> list[TranscriptionSegment]:
        """All done chunks' segments, merged with overlap dedup."""
        chunks = [Chunk(c.index, c.start, c.end) for c in self.chunks]
        per_chunk = [list(c.segments) if c.status == "done" else []
                     for c in self.chunks]
        return merge_chunk_segments(per_chunk, chunks, self.overlap_seconds)

    def transcript_text(self) -> str:
        return segments_to_text(self.merged_segments())

    def first_unfinished_index(self) -> int | None:
        for c in self.chunks:
            if c.status != "done":
                return c.index
        return None

    # -- persistence -----------------------------------------------------
    def save_new(self, db: Database) -> int:
        """Insert the project row; returns the id. Chunk rows are
        written by :meth:`save_chunk` as the run proceeds."""
        self.id = db.create_transcription_project(
            title=self.title, source_path=self.source_path,
            audio_format=self.audio_format, duration=self.duration,
            language=self.language, model=self.model,
            chunk_seconds=self.chunk_seconds,
            overlap_seconds=self.overlap_seconds, status=self.status)
        return self.id

    def save_chunk(self, db: Database, chunk: ChunkState) -> None:
        """Persist one chunk's state right when it finishes (or fails)."""
        if self.id is None:
            raise ValueError("Project has no id — call save_new() first.")
        db.save_chunk_state(
            self.id, chunk.index, chunk.start, chunk.end, chunk.status,
            segments=chunk.segment_dicts(), error=chunk.error)

    def save_transcript(self, db: Database) -> None:
        """Rebuild the stored transcript text from the merged segments
        and persist it with the current status."""
        if self.id is None:
            raise ValueError("Project has no id — call save_new() first.")
        db.update_transcription_project(
            self.id, transcript=self.transcript_text(),
            status=self.status, model=self.model)

    @classmethod
    def load(cls, db: Database, project_id: int) -> "TranscriptionProject | None":
        """Load a project and its chunk states from the database.
        Returns None when the id is unknown."""
        row = db.get_transcription_project(project_id)
        if row is None:
            return None
        project = cls(
            id=row["id"], title=row["title"],
            source_path=row.get("source_path", ""),
            audio_format=row.get("format", ""),
            duration=float(row.get("duration") or 0.0),
            language=row.get("language", "am") or "am",
            model=row.get("model", "") or "",
            status=row.get("status", "pending") or "pending",
            chunk_seconds=float(row.get("chunk_seconds") or 30.0),
            overlap_seconds=float(row.get("overlap_seconds") or 5.0),
        )
        for crow in db.get_chunk_states(project_id):
            segments = [
                TranscriptionSegment(
                    start=float(s.get("start", 0.0)),
                    end=float(s.get("end", 0.0)),
                    text=str(s.get("text", "")))
                for s in (crow.get("segments") or [])
                if isinstance(s, dict)
            ]
            project.chunks.append(ChunkState(
                index=int(crow["chunk_index"]),
                start=float(crow["start_sec"]),
                end=float(crow["end_sec"]),
                status=crow["status"],
                segments=segments,
                error=crow.get("error", "") or "",
            ))
        # A project whose chunk rows were never all written (e.g. the
        # app closed after chunk 0 finished, or a run was cancelled
        # before the later chunks were attempted) still needs its full
        # plan: fill in any missing chunk indices as pending.
        if project.duration > 0:
            have = {c.index for c in project.chunks}
            planned = {c.index: c for c in project.plan()}
            for index in sorted(planned):
                if index not in have:
                    c = planned[index]
                    project.chunks.append(
                        ChunkState(index=c.index, start=c.start, end=c.end))
            project.chunks.sort(key=lambda c: c.index)
        return project

    @classmethod
    def create_from_file(cls, title: str, source_path: str | Path,
                         duration: float, audio_format: str,
                         language: str = "am",
                         chunk_seconds: float = DEFAULT_CHUNK_SECONDS,
                         overlap_seconds: float = DEFAULT_OVERLAP_SECONDS,
                         ) -> "TranscriptionProject":
        """Build a fresh project (not yet saved) with its chunk plan."""
        project = cls(
            title=title, source_path=str(source_path),
            audio_format=audio_format, duration=float(duration),
            language=language, chunk_seconds=float(chunk_seconds),
            overlap_seconds=float(overlap_seconds))
        project.chunks = [
            ChunkState(index=c.index, start=c.start, end=c.end)
            for c in project.plan()
        ]
        return project


def rebuild_transcript(segments: list[TranscriptionSegment]) -> str:
    """Rebuild plain transcript text from a segment list."""
    return segments_to_text(segments)
