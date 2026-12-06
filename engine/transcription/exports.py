"""Transcript exports (Phase 6): TXT, DOCX, SRT, VTT, JSON.

All five formats are built from the same segment list
(:class:`engine.voice.asr.TranscriptionSegment`, absolute timestamps),
so they can never disagree with each other. Timestamps are preserved
in SRT, VTT, JSON and the DOCX (each paragraph carries its time
range); TXT is plain text by design — it is the only format without
timestamps, and the exporter says so in its docstring.

No words are invented here: an empty segment list exports an empty
transcript (SRT/VTT with no cues, JSON with an empty list). Segment
text is used verbatim, including any user edits — the exporters do
not "correct" anything.

The SRT/VTT parsers in this module exist so tests can parse an
export back and compare timings against the source segments
(round-trip verification); they are strict enough to catch a
malformed timestamp but lenient about blank lines.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from engine.voice.asr import TranscriptionSegment

#: A gap longer than this between segments starts a new paragraph in
#: the TXT/DOCX text (a pause in speech reads as a paragraph break).
PARAGRAPH_GAP_SECONDS = 2.0

EXPORT_FORMATS = ("txt", "docx", "srt", "vtt", "json")


def segments_to_text(segments: list[TranscriptionSegment]) -> str:
    """Plain text of the segments in time order.

    Segments are joined with a space; a gap longer than
    :data:`PARAGRAPH_GAP_SECONDS` starts a new paragraph (blank
    line). Empty-text segments contribute nothing.
    """
    parts: list[str] = []
    prev_end: float | None = None
    for seg in sorted(segments, key=lambda s: (s.start, s.end)):
        text = (seg.text or "").strip()
        if not text:
            continue
        if prev_end is not None and seg.start - prev_end > PARAGRAPH_GAP_SECONDS:
            parts.append("\n\n")
        elif parts and not parts[-1].endswith("\n\n"):
            parts.append(" ")
        parts.append(text)
        prev_end = seg.end
    return "".join(parts).strip()


def format_timestamp_srt(seconds: float) -> str:
    """HH:MM:SS,mmm (SRT)."""
    total_ms = max(0, int(round(float(seconds) * 1000)))
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def format_timestamp_vtt(seconds: float) -> str:
    """HH:MM:SS.mmm (WebVTT)."""
    return format_timestamp_srt(seconds).replace(",", ".")


def _parse_timestamp(value: str) -> float:
    """Parse an SRT (comma) or VTT (dot) timestamp to seconds."""
    match = re.fullmatch(r"(\d+):(\d{2}):(\d{2})[,.](\d{3})", value.strip())
    if not match:
        raise ValueError(f"Bad timestamp: {value!r}")
    hours, minutes, seconds, ms = (int(g) for g in match.groups())
    return hours * 3600 + minutes * 60 + seconds + ms / 1000.0


def export_txt(segments: list[TranscriptionSegment], path: str | Path) -> Path:
    """Plain text (no timestamps — the only format without them)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(segments_to_text(segments), encoding="utf-8")
    return path


def export_docx(segments: list[TranscriptionSegment], path: str | Path,
                title: str = "Transcript") -> Path:
    """DOCX: one timestamped paragraph per segment.

    Each paragraph is ``[mm:ss] text`` so the timing survives in a
    word processor; the document title is a heading.
    """
    from docx import Document

    from engine.transcription.audio_import import format_duration

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = Document()
    doc.add_heading(title, level=1)
    for seg in sorted(segments, key=lambda s: (s.start, s.end)):
        text = (seg.text or "").strip()
        if text:
            doc.add_paragraph(f"[{format_duration(seg.start)}] {text}")
    doc.save(str(path))
    return path


def export_srt(segments: list[TranscriptionSegment], path: str | Path) -> Path:
    """SubRip subtitles: index, ``HH:MM:SS,mmm --> HH:MM:SS,mmm``,
    text, blank line — per the SRT spec."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    cue = 0
    for seg in sorted(segments, key=lambda s: (s.start, s.end)):
        text = (seg.text or "").strip()
        if not text:
            continue
        cue += 1
        lines.append(str(cue))
        lines.append(f"{format_timestamp_srt(seg.start)} --> "
                     f"{format_timestamp_srt(seg.end)}")
        lines.append(text)
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def export_vtt(segments: list[TranscriptionSegment], path: str | Path) -> Path:
    """WebVTT subtitles: ``WEBVTT`` header, then cues with
    ``HH:MM:SS.mmm`` timestamps — per the WebVTT spec."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = ["WEBVTT", ""]
    for seg in sorted(segments, key=lambda s: (s.start, s.end)):
        text = (seg.text or "").strip()
        if not text:
            continue
        lines.append(f"{format_timestamp_vtt(seg.start)} --> "
                     f"{format_timestamp_vtt(seg.end)}")
        lines.append(text)
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def export_json(segments: list[TranscriptionSegment], path: str | Path,
                title: str = "", source: str = "", language: str = "",
                model: str = "", duration: float = 0.0) -> Path:
    """JSON: metadata + the full segment list (lossless round-trip)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "title": title,
        "source": source,
        "language": language,
        "model": model,
        "duration_seconds": float(duration),
        "segments": [
            {"start": float(s.start), "end": float(s.end),
             "text": s.text}
            for s in sorted(segments, key=lambda s: (s.start, s.end))
        ],
    }
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                    encoding="utf-8")
    return path


def export_transcript(segments: list[TranscriptionSegment], fmt: str,
                      path: str | Path, **kwargs) -> Path:
    """Dispatch to the exporter for ``fmt`` (one of EXPORT_FORMATS).

    ``kwargs`` carries the JSON/DOCX metadata (title, source,
    language, model, duration); each exporter takes only what it
    uses and ignores the rest."""
    fmt = fmt.lower().lstrip(".")
    if fmt == "txt":
        return export_txt(segments, path)
    if fmt == "docx":
        return export_docx(segments, path,
                           title=kwargs.get("title", "Transcript"))
    if fmt == "srt":
        return export_srt(segments, path)
    if fmt == "vtt":
        return export_vtt(segments, path)
    if fmt == "json":
        return export_json(
            segments, path,
            title=kwargs.get("title", ""),
            source=kwargs.get("source", ""),
            language=kwargs.get("language", ""),
            model=kwargs.get("model", ""),
            duration=kwargs.get("duration", 0.0))
    raise ValueError(f"Unknown export format {fmt!r} "
                     f"(expected one of {', '.join(EXPORT_FORMATS)})")


# -- parsers (round-trip verification) ---------------------------------

def parse_srt(text: str) -> list[TranscriptionSegment]:
    """Parse SRT text back into segments. Raises ValueError on a
    malformed cue."""
    segments: list[TranscriptionSegment] = []
    blocks = [b.strip() for b in text.strip().split("\n\n") if b.strip()]
    for block in blocks:
        lines = block.splitlines()
        if len(lines) < 3:
            raise ValueError(f"Malformed SRT cue: {block!r}")
        try:
            int(lines[0].strip())
        except ValueError as exc:
            raise ValueError(f"Malformed SRT cue (bad index): {block!r}") from exc
        if "-->" not in lines[1]:
            raise ValueError(f"Malformed SRT cue (no arrow): {block!r}")
        start_s, end_s = [p.strip() for p in lines[1].split("-->")]
        segments.append(TranscriptionSegment(
            start=_parse_timestamp(start_s),
            end=_parse_timestamp(end_s),
            text=" ".join(lines[2:]).strip()))
    return segments


def parse_vtt(text: str) -> list[TranscriptionSegment]:
    """Parse WebVTT text back into segments. Raises ValueError when
    the header is missing or a cue is malformed."""
    lines = [line for line in text.splitlines()]
    if not lines or lines[0].strip() != "WEBVTT":
        raise ValueError("Missing WEBVTT header")
    body = "\n".join(lines[1:])
    segments: list[TranscriptionSegment] = []
    for block in [b.strip() for b in body.strip().split("\n\n") if b.strip()]:
        cue_lines = block.splitlines()
        if "-->" not in cue_lines[0]:
            raise ValueError(f"Malformed VTT cue: {block!r}")
        start_s, end_s = [p.strip() for p in cue_lines[0].split("-->")]
        segments.append(TranscriptionSegment(
            start=_parse_timestamp(start_s),
            end=_parse_timestamp(end_s),
            text=" ".join(cue_lines[1:]).strip()))
    return segments
