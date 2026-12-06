"""GeezFlow long-form transcription (Phase 6): audio import, chunked
transcription, projects, exports and playback.

Built on the Phase 5 ASR engine — nothing here loads a model at
import time or at app startup. Importing this package only defines
the pipeline; the model loads when a transcription run starts.
"""

from engine.transcription.audio_import import (
    AudioImportError,
    AudioInfo,
    SUPPORTED_SUFFIXES,
    UnsupportedAudioError,
    decode_audio,
    decode_to_wav,
    format_duration,
    probe_audio,
)
from engine.transcription.chunker import (
    DEFAULT_CHUNK_SECONDS,
    DEFAULT_OVERLAP_SECONDS,
    Chunk,
    check_coverage,
    merge_chunk_segments,
    ownership_boundaries,
    plan_chunks,
)
from engine.transcription.exports import (
    EXPORT_FORMATS,
    export_docx,
    export_json,
    export_srt,
    export_transcript,
    export_txt,
    export_vtt,
    parse_srt,
    parse_vtt,
    segments_to_text,
)
from engine.transcription.pipeline import ChunkedTranscriber, PipelineError
from engine.transcription.playback import AudioPlayer, PlaybackError
from engine.transcription.project import (
    ChunkState,
    TranscriptionProject,
    rebuild_transcript,
)

__all__ = [
    "AudioImportError",
    "AudioInfo",
    "SUPPORTED_SUFFIXES",
    "UnsupportedAudioError",
    "decode_audio",
    "decode_to_wav",
    "format_duration",
    "probe_audio",
    "DEFAULT_CHUNK_SECONDS",
    "DEFAULT_OVERLAP_SECONDS",
    "Chunk",
    "check_coverage",
    "merge_chunk_segments",
    "ownership_boundaries",
    "plan_chunks",
    "EXPORT_FORMATS",
    "export_docx",
    "export_json",
    "export_srt",
    "export_transcript",
    "export_txt",
    "export_vtt",
    "parse_srt",
    "parse_vtt",
    "segments_to_text",
    "ChunkedTranscriber",
    "PipelineError",
    "AudioPlayer",
    "PlaybackError",
    "ChunkState",
    "TranscriptionProject",
    "rebuild_transcript",
]
