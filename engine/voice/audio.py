"""WAV audio helpers for GeezFlow voice features (Phase 5).

Only the Python standard library + numpy are used here, deliberately:

* ``faster-whisper`` 1.2.1 decodes audio files through PyAV, but the
  PyAV version pip currently resolves (19.x) removed the
  ``metadata_errors`` keyword faster-whisper passes to ``av.open``,
  so path-based ``transcribe()`` raises ``TypeError`` on this stack.
  GeezFlow therefore decodes WAV itself and hands faster-whisper a
  float32 numpy array (which it accepts natively). Non-WAV files are
  NOT silently attempted here — the ASR engine reports them as
  unsupported until Phase 6 (which can pin a compatible PyAV or use
  ffmpeg).
* Voice recordings are always written as 16 kHz mono 16-bit WAV, the
  format every ASR backend in this project consumes.
numpy is loaded lazily (Phase 8): importing this module must NOT
pull numpy in, so app startup stays light — numpy is only needed
when audio is actually decoded, resampled, written or measured.
Each function below imports it on first use.
"""

from __future__ import annotations

import wave
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np

TARGET_SR = 16000


def resample_mono_16k(audio: np.ndarray, sr: int) -> np.ndarray:
    """Resample mono float audio to 16 kHz (linear interpolation).

    Linear interpolation is adequate for a resample that only feeds
    an ASR model; it is not presented as studio-quality resampling.
    """
    import numpy as np

    audio = np.asarray(audio, dtype=np.float32)
    if sr == TARGET_SR:
        return audio
    if len(audio) == 0:
        return audio
    n_out = max(1, int(round(len(audio) * TARGET_SR / sr)))
    idx = np.linspace(0, len(audio) - 1, n_out)
    return np.interp(idx, np.arange(len(audio)), audio).astype(np.float32)


def load_wav_mono_16k(path: str | Path) -> np.ndarray:
    """Load a WAV file as mono float32 audio at 16 kHz, in [-1, 1].

    Raises ``ValueError`` for non-PCM-16 WAV data and ``OSError`` /
    ``wave.Error`` for unreadable files — callers turn those into a
    user-facing error, they are never swallowed.
    """
    path = Path(path)
    with wave.open(str(path), "rb") as w:
        channels = w.getnchannels()
        sr = w.getframerate()
        sampwidth = w.getsampwidth()
        frames = w.readframes(w.getnframes())
    if sampwidth != 2:
        raise ValueError(
            f"Unsupported WAV sample width: {sampwidth} bytes "
            f"(only 16-bit PCM is supported)")
    import numpy as np

    audio = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        audio = audio.reshape(-1, channels).mean(axis=1).astype(np.float32)
    return resample_mono_16k(audio, sr)


def write_wav(path: str | Path, audio: np.ndarray, sr: int = TARGET_SR) -> Path:
    """Write mono float32 audio in [-1, 1] as 16-bit PCM WAV."""
    import numpy as np

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = np.clip(np.asarray(audio, dtype=np.float32), -1.0, 1.0)
    pcm16 = (pcm * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(sr))
        w.writeframes(pcm16.tobytes())
    return path


def rms_level(audio: np.ndarray) -> float:
    """RMS level of a float32 chunk, 0.0 (silence) to ~1.0 (full scale)."""
    if audio is None or len(audio) == 0:
        return 0.0
    import numpy as np

    return float(np.sqrt(np.mean(np.asarray(audio, dtype=np.float32) ** 2)))
