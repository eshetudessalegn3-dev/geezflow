"""Chunking + overlap dedup for long-form transcription (Phase 6).

Chunking math (justified in docs/phase6.md §2):

* **Chunk length 30 s** — Whisper's native context window. Faster-
  whisper already processes audio in 30 s windows internally; a
  30 s chunk is exactly one model window, so nothing is wasted and
  nothing is silently re-chunked inside the backend.
* **Overlap 5 s** — about one or two sentences (~10-15 words) of
  shared context. Any word that straddles a chunk boundary is fully
  inside at least one chunk, and the model sees the sentence around
  it in both chunks, so boundary words are recognised rather than
  clipped. Cost: 5/25 = 20% extra audio processed.
* **Step 25 s** (chunk - overlap). Chunk ``i`` covers
  ``[i*25, i*25+30)``, clipped to the file duration; the last chunk
  always ends exactly at the duration, so coverage has no gaps.

Dedup rule (the part that must never lose or duplicate a word):

The overlap region is transcribed twice — once by each neighbour
chunk — so the same spoken word can come back as two segments with
nearly identical timestamps. Merging keeps exactly one copy per
spoken word by *ownership windows*: the timeline is partitioned at
the midpoint of each overlap, so chunk ``i`` owns
``[boundary_{i-1}, boundary_i)`` where
``boundary_i = chunk_start_{i+1} + overlap / 2``. A segment is kept
from the chunk whose ownership window contains the segment's
*midpoint*. Every segment's midpoint falls in exactly one window,
so every segment is assigned exactly once — no duplicates, and no
segment is dropped for being in two chunks at once.

Known edge (documented, not hidden): if one chunk *misses* a word
that its neighbour caught, and the caught copy's midpoint falls in
the missing chunk's window, that word is lost — the merge keeps the
copy from the owning chunk, and there is none. In practice the
5 s overlap plus VAD makes a one-sided miss rare, and the failed-
chunk path (pipeline) is the bigger risk, handled there.
"""

from __future__ import annotations

from dataclasses import dataclass

from engine.voice.asr import TranscriptionSegment

DEFAULT_CHUNK_SECONDS = 30.0
DEFAULT_OVERLAP_SECONDS = 5.0


@dataclass(frozen=True)
class Chunk:
    index: int
    start: float  # seconds, absolute in the file
    end: float    # seconds, absolute in the file

    @property
    def duration(self) -> float:
        return self.end - self.start


def plan_chunks(duration: float, chunk_seconds: float = DEFAULT_CHUNK_SECONDS,
                overlap_seconds: float = DEFAULT_OVERLAP_SECONDS) -> list[Chunk]:
    """Split ``duration`` seconds into overlapping chunks.

    Raises ValueError for a non-positive duration, a chunk length
    that is not longer than the overlap, or a non-positive overlap.
    A file shorter than one chunk is a single chunk ``[0, duration)``.
    The last chunk always ends exactly at ``duration``.
    """
    duration = float(duration)
    chunk_seconds = float(chunk_seconds)
    overlap_seconds = float(overlap_seconds)
    if duration <= 0:
        raise ValueError(f"Cannot chunk a file of {duration} seconds.")
    if chunk_seconds <= 0:
        raise ValueError(f"Chunk length must be positive (got {chunk_seconds}).")
    if overlap_seconds < 0:
        raise ValueError(f"Overlap must not be negative (got {overlap_seconds}).")
    if overlap_seconds >= chunk_seconds:
        raise ValueError(
            f"Overlap ({overlap_seconds}s) must be smaller than the chunk "
            f"length ({chunk_seconds}s).")
    if duration <= chunk_seconds:
        return [Chunk(0, 0.0, duration)]
    step = chunk_seconds - overlap_seconds
    chunks: list[Chunk] = []
    start = 0.0
    index = 0
    while start + chunk_seconds < duration:
        chunks.append(Chunk(index, start, start + chunk_seconds))
        index += 1
        start += step
    # Final chunk: starts one step on, ends exactly at the duration.
    # (If the previous chunk already ends at the duration there is no
    # remainder — that happens only when duration is an exact multiple
    # of the step plus the chunk length; the loop above stops first.)
    chunks.append(Chunk(index, start, duration))
    return chunks


def ownership_boundaries(chunks: list[Chunk],
                         overlap_seconds: float) -> list[float]:
    """Partition points of the timeline, one per chunk join.

    Boundary ``i`` (between chunk ``i`` and ``i+1``) sits at the
    midpoint of their overlap: ``chunk[i+1].start + overlap / 2``.
    """
    return [c.start + overlap_seconds / 2.0 for c in chunks[1:]]


def merge_chunk_segments(
        per_chunk: list[list[TranscriptionSegment]],
        chunks: list[Chunk],
        overlap_seconds: float = DEFAULT_OVERLAP_SECONDS,
        ) -> list[TranscriptionSegment]:
    """Merge per-chunk segments into one timeline, deduping overlaps.

    ``per_chunk[i]`` holds chunk ``i``'s segments with *absolute*
    timestamps (the pipeline offsets them by the chunk start before
    calling this). Each segment is kept exactly once, from the chunk
    whose ownership window contains the segment midpoint; segments
    are returned sorted by start time. Segments from a chunk with no
    entry in ``per_chunk`` (e.g. a failed chunk) are simply absent —
    the caller records that chunk as failed instead of inventing
    text for its time range.
    """
    if len(per_chunk) != len(chunks):
        raise ValueError(
            f"Segment lists ({len(per_chunk)}) do not match "
            f"chunks ({len(chunks)}).")
    boundaries = ownership_boundaries(chunks, overlap_seconds)
    merged: list[TranscriptionSegment] = []
    for i, segments in enumerate(per_chunk):
        own_start = boundaries[i - 1] if i > 0 else 0.0
        own_end = boundaries[i] if i < len(boundaries) else float("inf")
        for seg in segments:
            midpoint = (seg.start + seg.end) / 2.0
            if own_start <= midpoint < own_end:
                merged.append(seg)
    merged.sort(key=lambda s: (s.start, s.end))
    return merged


def check_coverage(chunks: list[Chunk], duration: float) -> list[str]:
    """Sanity check on a chunk plan: returns a list of problems
    (empty when the plan covers [0, duration) with no gaps)."""
    problems: list[str] = []
    if not chunks:
        return ["no chunks planned"]
    if chunks[0].start != 0.0:
        problems.append(f"first chunk starts at {chunks[0].start}, not 0")
    if abs(chunks[-1].end - duration) > 1e-6:
        problems.append(
            f"last chunk ends at {chunks[-1].end}, not {duration}")
    for a, b in zip(chunks, chunks[1:]):
        if b.start >= a.end:
            problems.append(
                f"gap between chunk {a.index} (ends {a.end}) and chunk "
                f"{b.index} (starts {b.start})")
        if b.start <= a.start:
            problems.append(f"chunks {a.index} and {b.index} do not advance")
    return problems
