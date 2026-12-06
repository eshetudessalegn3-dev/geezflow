"""Audio import for long-form transcription (Phase 6).

Decodes audio files of any FFmpeg-supported format to mono float32
audio at 16 kHz — the format the ASR engine consumes — without ever
loading a whole long file into RAM for transcription: callers decode
one chunk window at a time (see :func:`decode_audio` ``start``/``end``)
or stream a whole file to a temporary WAV
(see :func:`decode_to_wav`, used for playback caching).

Decoder decision (docs/phase6.md §1): PyAV pinned to 18.1.1.
pip currently resolves PyAV to 19.x, whose ``av.open()`` rejects the
``metadata_errors`` keyword faster-whisper 1.2.1 passes, which is why
Phase 5 could only decode WAV itself. PyAV 18.1.1 accepts that
keyword, decodes MP3/M4A/FLAC/OGG/WMA/AAC (verified headlessly on
real files), satisfies faster-whisper's ``av>=11`` requirement, and
ships Windows + Linux wheels — so the Windows installer needs no
system ffmpeg. WAV files still go through the stdlib path in
``engine.voice.audio`` and never touch PyAV.

Every failure is a loud, specific error — never a silent empty
result and never a guessed format:

* unknown suffix -> :class:`UnsupportedAudioError` naming the suffix
  and the supported list;
* unreadable / corrupt file -> :class:`AudioImportError` with the
  underlying decoder message;
* PyAV missing -> :class:`AudioImportError` naming the pinned
  requirement (``av==18.1.1``).
"""

from __future__ import annotations

import wave
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np

from engine.voice.audio import TARGET_SR, load_wav_mono_16k, resample_mono_16k

#: Suffixes accepted by the file picker. Anything else is rejected
#: with a clear error instead of being probed and mis-decoded.
#: (Whether a file in one of these suffixes *actually* decodes is
#: decided by the probe — a renamed .txt will fail loudly there.)
SUPPORTED_SUFFIXES = (
    ".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".oga",
    ".wma", ".aiff", ".aif", ".webm",
)

#: Suffixes that go through the stdlib WAV path (no PyAV needed).
_WAV_SUFFIXES = (".wav",)


class AudioImportError(RuntimeError):
    """An audio file could not be probed or decoded."""


class UnsupportedAudioError(AudioImportError):
    """The file's format is not supported for import."""


@dataclass
class AudioInfo:
    """What :func:`probe_audio` found — no audio is decoded to get this."""

    path: Path
    format_name: str      # container/codec name, e.g. "mp3", "flac", "wav"
    duration: float       # seconds (0.0 when the container reports none)
    sample_rate: int      # native sample rate of the audio stream
    channels: int
    codec: str = ""       # codec name, e.g. "mp3float", "aac", "flac"


def _check_suffix(path: Path) -> None:
    suffix = path.suffix.lower()
    if suffix not in SUPPORTED_SUFFIXES:
        raise UnsupportedAudioError(
            f"Unsupported audio format '{suffix or '(no extension)'}' "
            f"for {path.name}. Supported formats: "
            + ", ".join(SUPPORTED_SUFFIXES) + ".")


def _require_pyav():
    try:
        import av  # noqa: F401
        return av
    except Exception as exc:
        raise AudioImportError(
            "Audio import needs PyAV (av==18.1.1 in requirements.txt) "
            "to decode this format, and it is not installed. "
            "WAV files do not need it.") from exc


def probe_audio(path: str | Path) -> AudioInfo:
    """Return duration / format / stream info without decoding audio.

    Raises :class:`UnsupportedAudioError` for an unknown suffix,
    :class:`AudioImportError` when the file is missing, unreadable,
    or has no audio stream.
    """
    path = Path(path)
    _check_suffix(path)
    if not path.exists():
        raise AudioImportError(f"Audio file not found: {path}")
    if path.suffix.lower() in _WAV_SUFFIXES:
        return _probe_wav(path)
    av = _require_pyav()
    try:
        with av.open(str(path), mode="r",
                     metadata_errors="ignore") as container:
            if not container.streams.audio:
                raise AudioImportError(
                    f"{path.name} has no audio stream.")
            stream = container.streams.audio[0]
            duration = 0.0
            if stream.duration is not None and stream.time_base is not None:
                duration = float(stream.duration * stream.time_base)
            elif container.duration is not None:
                duration = float(container.duration) / 1_000_000
            return AudioInfo(
                path=path,
                format_name=str(container.format.name or path.suffix[1:]),
                duration=duration,
                sample_rate=int(stream.rate or 0),
                channels=int(stream.channels or 0),
                codec=str(stream.codec_context.name or ""),
            )
    except AudioImportError:
        raise
    except Exception as exc:
        raise AudioImportError(
            f"Could not read audio {path.name}: {exc}") from exc


def _probe_wav(path: Path) -> AudioInfo:
    try:
        with wave.open(str(path), "rb") as w:
            frames = w.getnframes()
            sr = w.getframerate()
            return AudioInfo(
                path=path,
                format_name="wav",
                duration=frames / sr if sr else 0.0,
                sample_rate=sr,
                channels=w.getnchannels(),
                codec=f"pcm{8 * w.getsampwidth()}",
            )
    except Exception as exc:
        raise AudioImportError(
            f"Could not read WAV {path.name}: {exc}") from exc


def decode_audio(path: str | Path, start: float = 0.0,
                 end: float | None = None) -> np.ndarray:
    """Decode ``[start, end)`` seconds as mono float32 audio at 16 kHz.

    Only the requested window is decoded (chunked transcription calls
    this per chunk), so a 2-hour file never sits in RAM whole. For
    non-WAV input the container is seeked to just before ``start``
    and decoded forward, trimming to the exact window — seeking is
    keyframe-based, so the trim is what makes the window exact.

    Raises the same errors as :func:`probe_audio`. ``end`` defaults
    to the end of the file. An empty window returns an empty array.
    """
    import numpy as np

    path = Path(path)
    _check_suffix(path)
    if not path.exists():
        raise AudioImportError(f"Audio file not found: {path}")
    start = max(0.0, float(start))
    if end is not None and float(end) <= start:
        return np.zeros(0, dtype=np.float32)
    if path.suffix.lower() in _WAV_SUFFIXES:
        return _decode_wav_window(path, start, end)
    av = _require_pyav()
    try:
        return _decode_with_pyav(av, path, start, end)
    except AudioImportError:
        raise
    except Exception as exc:
        raise AudioImportError(
            f"Could not decode audio {path.name}: {exc}") from exc


def _decode_wav_window(path: Path, start: float,
                       end: float | None) -> np.ndarray:
    """Read only the ``[start, end)`` window of a WAV file.

    Uses ``wave.setpos`` to seek, so a 2-hour WAV is never loaded
    whole — only the requested window (one chunk) is read.
    """
    import numpy as np

    try:
        with wave.open(str(path), "rb") as w:
            channels = w.getnchannels()
            sr = w.getframerate()
            sampwidth = w.getsampwidth()
            total = w.getnframes()
            if sampwidth != 2:
                raise AudioImportError(
                    f"Unsupported WAV sample width: {sampwidth} bytes "
                    "(only 16-bit PCM is supported)")
            i0 = min(total, max(0, int(round(start * sr))))
            i1 = total if end is None else min(
                total, max(0, int(round(float(end) * sr))))
            if i1 <= i0:
                return np.zeros(0, dtype=np.float32)
            w.setpos(i0)
            frames = w.readframes(i1 - i0)
    except AudioImportError:
        raise
    except Exception as exc:
        raise AudioImportError(
            f"Could not read WAV {path.name}: {exc}") from exc
    audio = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        audio = audio.reshape(-1, channels).mean(axis=1).astype(np.float32)
    return resample_mono_16k(audio, sr)


def _resampled_frames(container, stream, resampler):
    """Yield 16 kHz mono s16 frames, flushing the resampler at the
    end so the final partial frame is not lost."""
    for frame in container.decode(stream):
        yield from resampler.resample(frame)
    yield from resampler.resample(None)


def _decode_with_pyav(av, path: Path, start: float,
                      end: float | None) -> np.ndarray:
    from av.audio.resampler import AudioResampler

    import numpy as np

    resampler = AudioResampler(format="s16", layout="mono", rate=TARGET_SR)
    out: list[np.ndarray] = []
    produced = 0  # samples decoded so far at 16 kHz (before trimming)
    emitted = 0   # samples kept in `out`
    want = None if end is None else int(round((end - start) * TARGET_SR))
    skip = int(round(start * TARGET_SR))  # samples to drop from the front
    done = False
    with av.open(str(path), mode="r", metadata_errors="ignore") as container:
        stream = container.streams.audio[0]
        # Seek to just before the window; decoding then trims exactly.
        # Seeking is keyframe-based, so land up to 1 s early and skip.
        seek_target = max(0.0, start - 1.0)
        if seek_target > 0:
            try:
                container.seek(int(seek_target / stream.time_base),
                               stream=stream)
            except Exception:
                pass  # fall back to decoding from the start
        for resampled in _resampled_frames(container, stream, resampler):
            if done:
                break
            pcm = resampled.to_ndarray()  # (1, n) int16
            chunk = pcm.reshape(-1).astype(np.float32) / 32768.0
            if produced + len(chunk) <= skip:
                produced += len(chunk)
                continue
            if produced < skip:
                chunk = chunk[skip - produced:]
                produced = skip
            if want is not None:
                chunk = chunk[:max(0, want - emitted)]
            if len(chunk) == 0:
                continue
            out.append(chunk)
            produced += len(chunk)
            emitted += len(chunk)
            if want is not None and emitted >= want:
                done = True
    if not out:
        return np.zeros(0, dtype=np.float32)
    audio = np.concatenate(out).astype(np.float32)
    if want is not None:
        audio = audio[:want]
    return audio


def decode_to_wav(src: str | Path, dest: str | Path,
                  max_seconds: float | None = None) -> Path:
    """Decode a whole file to 16 kHz mono 16-bit WAV, streaming.

    Frames are written as they are decoded, so RAM stays flat
    (~one decode frame at a time) however long the file is. Used to
    build the playback cache: a 1-hour file becomes a ~115 MB temp
    WAV on disk (16,000 samples/s x 2 bytes), which the player then
    streams in small blocks. WAV input is copied through the same
    path (resampled if needed) so playback always sees one format.

    ``max_seconds`` (Phase 8, Low-memory mode) caps the cache: only
    the first ``max_seconds`` of audio are decoded, so the temp file
    stays bounded (600 s ≈ 19 MB). ``None`` means no cap.
    """
    src = Path(src)
    dest = Path(dest)
    _check_suffix(src)
    if not src.exists():
        raise AudioImportError(f"Audio file not found: {src}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        av = _require_pyav()
    except AudioImportError:
        av = None
    if av is None:
        # No PyAV: only WAV can be decoded, via the stdlib whole-file
        # path (the playback cache for a long file is the one place a
        # whole file is loaded; non-WAV import is refused outright).
        if src.suffix.lower() not in _WAV_SUFFIXES:
            raise AudioImportError(
                "Audio import needs PyAV (av==18.1.1 in requirements.txt) "
                "to decode this format, and it is not installed.")
        from engine.voice.audio import write_wav
        if max_seconds is not None:
            # Capped: windowed decode reads only the first
            # max_seconds (never the whole file).
            return write_wav(dest, decode_audio(src, 0.0, max_seconds),
                             TARGET_SR)
        return write_wav(dest, load_wav_mono_16k(src), TARGET_SR)
    try:
        _decode_to_wav_pyav(av, src, dest, max_seconds=max_seconds)
    except Exception as exc:
        raise AudioImportError(
            f"Could not decode audio {src.name}: {exc}") from exc
    return dest


def _decode_to_wav_pyav(av, src: Path, dest: Path,
                        max_seconds: float | None = None) -> None:
    from av.audio.resampler import AudioResampler

    resampler = AudioResampler(format="s16", layout="mono", rate=TARGET_SR)
    budget = (None if max_seconds is None
              else max(0, int(round(float(max_seconds) * TARGET_SR))))
    written = 0
    with av.open(str(src), mode="r", metadata_errors="ignore") as container:
        stream = container.streams.audio[0]
        with wave.open(str(dest), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(TARGET_SR)
            for resampled in _resampled_frames(container, stream, resampler):
                pcm = resampled.to_ndarray().reshape(-1)
                if budget is not None:
                    remaining = budget - written
                    if remaining <= 0:
                        break
                    pcm = pcm[:remaining]
                w.writeframes(pcm.astype("<i2").tobytes())
                written += len(pcm)
                if budget is not None and written >= budget:
                    break


def format_duration(seconds: float) -> str:
    """mm:ss or hh:mm:ss for display."""
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"
