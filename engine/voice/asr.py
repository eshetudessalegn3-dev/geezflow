"""ASR (automatic speech recognition) backends for GeezFlow (Phase 5).

Design (see docs/phase5.md for the verified model table):

* :class:`ASREngine` — the backend interface every engine implements:
  ``load(model_path)``, ``transcribe(wav_path)``,
  ``transcribe_segments(wav_path)`` (yields *finalised* segments as
  they are produced — the UI appends those, never unstable partials),
  ``unload()``, ``is_available()``. No model is ever loaded at app
  startup and no engine is constructed with a model loaded; the
  voice page loads the active model only when the user presses Stop
  (or Test) and unloads it afterwards.
* :class:`FasterWhisperEngine` — the one real backend, built on
  ``faster-whisper`` (CTranslate2, CPU, int8). It loads any local
  directory in CTranslate2 Whisper format (``model.bin`` +
  ``config.json`` + tokenizer files): the Systran tiny/small models
  download in that format, and Shook Tiny (a Transformers checkpoint)
  works after the one-time ``ct2-transformers-converter`` step
  documented in docs/phase5.md and implemented in
  ``engine/voice/convert.py``. Loading a raw Transformers directory
  raises a clear error naming the missing ``model.bin`` — it is
  never silently mis-read.
* Silence / no-speech handling is real, not faked: transcription
  runs with Silero VAD filtering (``vad_filter=True``), which was
  verified on this machine to return *empty* output for silence
  where the same model without VAD hallucinated repeated Amharic
  words (see docs/phase5.md §4). An empty result is returned as an
  empty result — never invented text.
* Audio decoding is done in ``engine/voice/audio.py`` (stdlib WAV +
  numpy) and the float array is passed to faster-whisper, because
  the PyAV version pip currently resolves (19.x) breaks
  faster-whisper 1.2.1's file-path decoding (``av.open`` rejects the
  ``metadata_errors`` keyword). Only WAV input is supported in
  Phase 5; anything else raises :class:`UnsupportedAudioError`.
  Phase 6 (long-form transcription) can add MP3/etc. via a pinned
  PyAV or ffmpeg.
"""

from __future__ import annotations

import abc
from dataclasses import dataclass, field
from pathlib import Path

from engine.voice.audio import load_wav_mono_16k

SUPPORTED_SUFFIXES = (".wav",)


class ASRError(RuntimeError):
    """An ASR step failed (load / transcribe / unload)."""


class UnsupportedAudioError(ASRError):
    """The audio file format is not supported by this backend."""


class ModelNotFoundError(ASRError):
    """The model directory does not exist or is not a usable model."""


@dataclass
class TranscriptionSegment:
    start: float  # seconds
    end: float    # seconds
    text: str


@dataclass
class TranscriptionResult:
    text: str
    segments: list[TranscriptionSegment] = field(default_factory=list)
    language: str = ""
    language_probability: float = 0.0
    duration: float = 0.0  # seconds of audio transcribed
    model_id: str = ""


class ASREngine(abc.ABC):
    """Backend interface. Implementations must be usable headless."""

    #: human-readable backend name, e.g. "faster-whisper (CPU, int8)"
    name = "base"

    def __init__(self):
        self.model_id: str = ""
        self.model_path: Path | None = None
        self._loaded = False

    @property
    def is_loaded(self) -> bool:
        return self._loaded

    @classmethod
    @abc.abstractmethod
    def is_available(cls) -> bool:
        """True when the backend's runtime dependency imports."""

    @abc.abstractmethod
    def load(self, model_path: str | Path, model_id: str = "") -> None:
        """Load a model directory. Raises ASRError on failure."""

    @abc.abstractmethod
    def transcribe(self, wav_path: str | Path,
                   language: str = "am") -> TranscriptionResult:
        """Transcribe a WAV file; returns only finalised text."""

    def transcribe_segments(self, wav_path: str | Path,
                            language: str = "am"):
        """Yield finalised segments as they are produced.

        Default implementation transcribes whole-file and yields its
        segments; streaming backends may override. Callers must treat
        each yielded segment as final — it is never revised later.
        """
        result = self.transcribe(wav_path, language=language)
        yield from result.segments

    @abc.abstractmethod
    def unload(self) -> None:
        """Free the model. Safe to call when not loaded."""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.unload()
        return False


class FasterWhisperEngine(ASREngine):
    """faster-whisper backend (CTranslate2, CPU, int8, VAD-filtered).

    ``compute_type`` is ``int8`` on CPU by default: the verified
    configuration on this machine (Shook Tiny int8: 7.9 s of Amharic
    in ~1.7 s on 4 vCPUs). ``vad_filter=True`` is the default because
    it is what stops silence hallucination (verified, docs/phase5.md).
    """

    name = "faster-whisper (CPU, int8)"

    def __init__(self, device: str = "cpu", compute_type: str = "int8",
                 vad_filter: bool = True):
        super().__init__()
        self.device = device
        self.compute_type = compute_type
        self.vad_filter = vad_filter
        self._model = None

    @classmethod
    def is_available(cls) -> bool:
        try:
            import faster_whisper  # noqa: F401
            return True
        except Exception:
            return False

    def load(self, model_path: str | Path, model_id: str = "") -> None:
        if not self.is_available():
            raise ASRError(
                "faster-whisper is not installed. Install it with "
                "`pip install faster-whisper==1.2.1` (see requirements.txt).")
        path = Path(model_path)
        if path.is_dir():
            if not (path / "model.bin").exists():
                raise ModelNotFoundError(
                    f"{path} is not a CTranslate2 Whisper model (no model.bin). "
                    "Transformers checkpoints (e.g. Shook Tiny as downloaded "
                    "from Hugging Face) must first be converted with "
                    "`ct2-transformers-converter` — see docs/phase5.md §3.")
            if not (path / "config.json").exists():
                raise ModelNotFoundError(
                    f"{path} is missing config.json and cannot be loaded.")
            load_arg = str(path)
        else:
            # Not a local directory: hand the string to faster-whisper
            # as a model name ("tiny", "small", ...) or a Hugging Face
            # repo id in CTranslate2 format — it downloads it to its
            # own cache. A raw Transformers repo id fails here with
            # "Unable to open file 'model.bin'", which is the honest
            # signal that conversion is needed first.
            load_arg = str(model_path)
        try:
            from faster_whisper import WhisperModel
            self._model = WhisperModel(
                load_arg, device=self.device,
                compute_type=self.compute_type)
        except Exception as exc:
            raise ASRError(f"Could not load model from {path}: {exc}") from exc
        self.model_path = path
        self.model_id = model_id or path.name
        self._loaded = True

    def _decode(self, wav_path: str | Path):
        path = Path(wav_path)
        if path.suffix.lower() not in SUPPORTED_SUFFIXES:
            raise UnsupportedAudioError(
                f"Only WAV audio is supported in Phase 5 (got "
                f"'{path.suffix}'). Convert the file to WAV first.")
        if not path.exists():
            raise ASRError(f"Audio file not found: {path}")
        try:
            return load_wav_mono_16k(path)
        except Exception as exc:
            raise ASRError(f"Could not read audio {path}: {exc}") from exc

    def transcribe(self, wav_path: str | Path,
                   language: str = "am") -> TranscriptionResult:
        if not self._loaded or self._model is None:
            raise ASRError("No model loaded — call load() first.")
        audio = self._decode(wav_path)
        result = self._run(audio, language)
        return result

    def transcribe_segments(self, wav_path: str | Path,
                            language: str = "am"):
        if not self._loaded or self._model is None:
            raise ASRError("No model loaded — call load() first.")
        audio = self._decode(wav_path)
        # faster-whisper returns a generator of segments; yielding
        # them as they arrive is exactly "finalised segments only" —
        # each segment is complete when yielded, never revised.
        segments, info = self._model.transcribe(
            audio, language=language or None,
            vad_filter=self.vad_filter)
        for seg in segments:
            yield TranscriptionSegment(
                start=float(seg.start), end=float(seg.end),
                text=str(seg.text))

    def _run(self, audio, language: str) -> TranscriptionResult:
        try:
            segments, info = self._model.transcribe(
                audio, language=language or None,
                vad_filter=self.vad_filter)
            seg_list = [
                TranscriptionSegment(start=float(s.start),
                                     end=float(s.end), text=str(s.text))
                for s in segments
            ]
        except Exception as exc:
            raise ASRError(f"Transcription failed: {exc}") from exc
        return TranscriptionResult(
            text="".join(s.text for s in seg_list),
            segments=seg_list,
            language=str(getattr(info, "language", "") or ""),
            language_probability=float(
                getattr(info, "language_probability", 0.0) or 0.0),
            duration=float(getattr(info, "duration", 0.0) or 0.0),
            model_id=self.model_id,
        )

    def unload(self) -> None:
        self._model = None
        self.model_path = None
        self._loaded = False


def create_engine(model_path: str | Path | None = None) -> ASREngine:
    """Return the real backend for this install.

    Currently there is exactly one real backend (faster-whisper).
    Raises ASRError when it is unavailable, instead of returning a
    fake engine that would pretend to transcribe.
    """
    if not FasterWhisperEngine.is_available():
        raise ASRError(
            "No ASR backend is available (faster-whisper is not "
            "installed). Install the Phase 5 dependencies from "
            "requirements.txt; voice typing stays disabled until then.")
    return FasterWhisperEngine()
