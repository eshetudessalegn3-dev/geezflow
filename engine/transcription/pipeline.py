"""Chunked transcription pipeline (Phase 6): run a long file through
the Phase 5 ASR engine one chunk at a time.

The pipeline owns *no* Qt and *no* database connection — it runs in a
worker thread and reports through plain callbacks, so the UI thread
stays responsive and the database stays on one thread. The UI wires
the callbacks to Qt signals (see ``ui/transcription.py``).

Guarantees:

* **Bounded memory.** Each chunk is decoded on its own
  (``decode_audio(path, start, end)``), written to a small temp WAV,
  transcribed, and deleted. Only one chunk's audio (~30 s, ~2 MB)
  is in memory at a time — never the whole file.
* **Progress.** ``progress_cb(done_chunks, total_chunks)`` fires
  after every chunk, including chunks skipped as already done.
* **Cancellation.** ``stop_event`` is checked between chunks (and
  while paused); the run stops cleanly with status ``cancelled``
  and every finished chunk kept. Cancelling never discards work.
* **Pause.** ``pause_event`` pauses *between* chunks — the engine
  is never interrupted mid-chunk, so a paused run resumes exactly
  at the next chunk boundary.
* **Error recovery.** A chunk that raises is retried once. If it
  still fails it is marked ``failed`` with its time range and the
  error, the run continues with the next chunk, and the failed chunk
  is listed in the result — never silently dropped. A later Resume
  retries failed chunks.
* **Engine reuse (Phase 8).** By default the engine is unloaded
  when the run finishes (the ``finally`` in :meth:`run`). With
  ``keep_loaded=True`` the engine stays loaded after the run and
  is exposed as :attr:`engine`, so the caller can reuse it for the
  next run without paying a model load each time — a second run
  with the same model skips ``load()`` entirely. Call
  :meth:`close` to unload it. Low-memory mode (see
  ``app/configuration.py``) always runs with ``keep_loaded=False``:
  the model is unloaded after every transcription, never kept
  resident.
* **Resume.** Chunks whose saved state is ``done`` (passed in as
  ``existing_states``) are reused without re-transcribing; their
  segments go straight into the merged result.
* **Faithful output.** The engine's segments are used verbatim,
  only offset by the chunk start. Nothing is corrected, completed
  or invented; an empty chunk result stays empty.
"""

from __future__ import annotations

import tempfile
import threading
import time
from pathlib import Path

from engine.transcription.audio_import import (
    AudioImportError,
    decode_audio,
    probe_audio,
)
from engine.transcription.chunker import (
    DEFAULT_CHUNK_SECONDS,
    DEFAULT_OVERLAP_SECONDS,
    Chunk,
    merge_chunk_segments,
    plan_chunks,
)
from engine.transcription.project import ChunkState
from engine.voice.asr import ASREngine, TranscriptionSegment
from engine.voice.audio import TARGET_SR, write_wav


class PipelineError(RuntimeError):
    """The pipeline itself failed (bad file, no model, engine error)."""


class ChunkedTranscriber:
    """Transcribe one audio file chunk by chunk.

    Callbacks (all optional, called from the worker thread):

    * ``progress_cb(done, total)`` — after each chunk finishes,
      fails, or is skipped as already done.
    * ``chunk_done_cb(chunk_state)`` — after each chunk reaches a
      terminal state (``done`` or ``failed``); the caller persists
      it immediately, which is what makes resume possible.
    """

    def __init__(self, audio_path: str | Path,
                 engine_factory=None, model_path: str | Path | None = None,
                 model_id: str = "", language: str = "am",
                 chunk_seconds: float = DEFAULT_CHUNK_SECONDS,
                 overlap_seconds: float = DEFAULT_OVERLAP_SECONDS,
                 existing_states: list[ChunkState] | None = None,
                 progress_cb=None, chunk_done_cb=None,
                 stop_event: threading.Event | None = None,
                 pause_event: threading.Event | None = None,
                 keep_loaded: bool = False):
        self.audio_path = Path(audio_path)
        self.engine_factory = engine_factory
        self.model_path = Path(model_path) if model_path else None
        self.model_id = model_id
        self.language = language
        self.chunk_seconds = chunk_seconds
        self.overlap_seconds = overlap_seconds
        self.progress_cb = progress_cb
        self.chunk_done_cb = chunk_done_cb
        self.stop_event = stop_event or threading.Event()
        self.pause_event = pause_event or threading.Event()
        self.existing_states: dict[int, ChunkState] = {
            s.index: s for s in (existing_states or [])}
        # Phase 8: when True the engine stays loaded after run()
        # (see the module docstring); the loaded engine is exposed
        # as self.engine so the caller can reuse or close() it.
        self.keep_loaded = keep_loaded
        self.engine: ASREngine | None = None

    def close(self) -> None:
        """Unload the engine kept by ``keep_loaded=True``.

        No-op when nothing is kept (the default path unloads in
        ``run()``'s ``finally`` already). Safe to call repeatedly.
        """
        engine, self.engine = self.engine, None
        if engine is not None:
            try:
                engine.unload()
            except Exception:
                pass

    def _engine_matches(self, engine: ASREngine) -> bool:
        """True when ``engine`` is already loaded with this run's
        model — then ``load()`` can be skipped and the model reused
        as-is (no reload cost)."""
        return bool(
            getattr(engine, "is_loaded", False)
            and getattr(engine, "model_path", None) == self.model_path
            and getattr(engine, "model_id", "") == self.model_id)

    # -- public ------------------------------------------------------------
    def run(self) -> dict:
        """Run the transcription. Returns a result dict::

            {"status": "done" | "cancelled" | "failed",
             "segments": [merged TranscriptionSegment, ...],
             "chunks": [ChunkState, ...],
             "failed_chunks": [ChunkState, ...],
             "error": "" | message}

        ``status`` is ``done`` when every chunk finished (some may
        have failed — those are listed, not hidden); ``cancelled``
        when the stop event fired; ``failed`` only when the pipeline
        itself could not run at all (bad file, engine would not load).
        """
        try:
            info = probe_audio(self.audio_path)
        except AudioImportError as exc:
            return self._result("failed", [], [], str(exc))
        if info.duration <= 0:
            return self._result(
                "failed", [], [],
                f"{self.audio_path.name} reports no duration — the file "
                "may be empty or corrupt.")
        chunks = plan_chunks(info.duration, self.chunk_seconds,
                             self.overlap_seconds)
        states: list[ChunkState] = []
        for chunk in chunks:
            saved = self.existing_states.get(chunk.index)
            if saved is not None and saved.status == "done":
                states.append(saved)
            else:
                states.append(ChunkState(index=chunk.index,
                                         start=chunk.start, end=chunk.end))
        if self.engine_factory is None:
            return self._result(
                "failed", states, [],
                "No ASR engine was provided (no model installed?).")
        engine = None
        try:
            engine = self.engine_factory()
            self.engine = engine
            if not self._engine_matches(engine):
                engine.load(self.model_path, model_id=self.model_id)
        except Exception as exc:
            self.engine = None
            return self._result(
                "failed", states, [],
                f"Could not load the speech model: {exc}")
        try:
            return self._run_chunks(engine, chunks, states)
        finally:
            if not self.keep_loaded:
                try:
                    engine.unload()
                except Exception:
                    pass
                self.engine = None

    # -- internals ---------------------------------------------------------
    def _run_chunks(self, engine: ASREngine, chunks: list[Chunk],
                    states: list[ChunkState]) -> dict:
        total = len(chunks)
        done_count = sum(1 for s in states if s.status == "done")
        with tempfile.TemporaryDirectory(prefix="geezflow-chunk-") as tmp:
            tmpdir = Path(tmp)
            for chunk, state in zip(chunks, states):
                if state.status == "done":
                    self._report_progress(done_count, total)
                    continue
                if self.stop_event.is_set():
                    return self._result("cancelled", states,
                                        self._failed(states), "")
                self._wait_if_paused()
                if self.stop_event.is_set():
                    return self._result("cancelled", states,
                                        self._failed(states), "")
                state.status = "running"
                self._transcribe_chunk(engine, chunk, state, tmpdir)
                if state.status == "done":
                    done_count += 1
                if self.chunk_done_cb is not None:
                    self.chunk_done_cb(state)
                self._report_progress(done_count, total)
                if self.stop_event.is_set():
                    return self._result("cancelled", states,
                                        self._failed(states), "")
        if self.stop_event.is_set():
            return self._result("cancelled", states, self._failed(states), "")
        failed = self._failed(states)
        segments = self._merge(states)
        return self._result("done", states, failed, "", segments=segments)

    def _wait_if_paused(self) -> None:
        """Wait while pause is set, checking the stop event so a
        paused run can still be cancelled."""
        while self.pause_event.is_set() and not self.stop_event.is_set():
            time.sleep(0.1)

    def _transcribe_chunk(self, engine: ASREngine, chunk: Chunk,
                          state: ChunkState, tmpdir: Path) -> None:
        """Transcribe one chunk; retries once, then marks it failed."""
        last_error: Exception | None = None
        for _attempt in range(2):
            try:
                wav_path = tmpdir / f"chunk-{chunk.index}.wav"
                audio = decode_audio(self.audio_path, chunk.start, chunk.end)
                if len(audio) == 0:
                    # Silence / empty window: an honest empty result,
                    # not an error — the chunk is done with no segments.
                    state.segments = []
                    state.status = "done"
                    state.error = ""
                    return
                write_wav(wav_path, audio, TARGET_SR)
                segments = [
                    TranscriptionSegment(
                        start=float(seg.start) + chunk.start,
                        end=float(seg.end) + chunk.start,
                        text=str(seg.text))
                    for seg in engine.transcribe_segments(
                        wav_path, language=self.language)
                ]
                state.segments = segments
                state.status = "done"
                state.error = ""
                return
            except Exception as exc:  # noqa: BLE001 - retried, then recorded
                last_error = exc
        state.segments = []
        state.status = "failed"
        state.error = (f"Chunk {chunk.index} ({chunk.start:.1f}s–"
                       f"{chunk.end:.1f}s) failed after 1 retry: {last_error}")

    def _merge(self, states: list[ChunkState]) -> list[TranscriptionSegment]:
        chunks = [Chunk(s.index, s.start, s.end) for s in states]
        per_chunk = [list(s.segments) if s.status == "done" else []
                     for s in states]
        return merge_chunk_segments(per_chunk, chunks, self.overlap_seconds)

    @staticmethod
    def _failed(states: list[ChunkState]) -> list[ChunkState]:
        return [s for s in states if s.status == "failed"]

    def _report_progress(self, done: int, total: int) -> None:
        if self.progress_cb is not None:
            self.progress_cb(done, total)

    def _result(self, status: str, states: list[ChunkState],
                failed: list[ChunkState], error: str,
                segments: list[TranscriptionSegment] | None = None) -> dict:
        if segments is None:
            segments = self._merge(states) if states else []
        return {
            "status": status,
            "segments": segments,
            "chunks": states,
            "failed_chunks": failed,
            "error": error,
        }
