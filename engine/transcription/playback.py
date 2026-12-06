"""Audio playback for the transcription workspace (Phase 6).

Plays the 16 kHz mono WAV cache built by
:func:`engine.transcription.audio_import.decode_to_wav` through
``sounddevice`` (PortAudio) — the same output path Phase 5 uses for
microphone input, in reverse.

Memory trade-off (documented, not hidden): playback does NOT decode
the source file on the fly. The UI decodes it once into a temporary
16 kHz mono 16-bit WAV (``~32 KB/s`` of audio, so 1 hour ≈ 115 MB
*on disk*), and this player streams that file in small blocks
(4,096 frames ≈ 256 ms). RAM stays flat however long the file is;
the cost is one temp file per open project, deleted when the project
is closed or the app exits. Decoding on the fly per seek would avoid
the temp file but would re-decode from the (possibly compressed)
source on every seek — slower and more failure-prone.

Position is clock-based: ``position = seek_base + time spent
playing`` (pauses excluded), updated from ``time.monotonic``. It can
drift a few tens of milliseconds from the hardware cursor under
load; for "click a segment to jump to that time" that is inaudible.
The player never claims sample-accurate position.

States: ``idle`` -> ``playing`` <-> ``paused`` -> ``idle`` (stop) or
``ended`` (reached the end of the file; Play restarts from 0).
``seek()`` works in any state and clamps to ``[0, duration]``.
When no audio output exists (no sounddevice / no output device)
``play()`` raises :class:`PlaybackError` with a plain message
instead of pretending to play — the state machine itself (play /
pause / seek / position) is still fully testable headlessly through
the ``stream_factory`` seam, exactly like Phase 5's fake capture
stream.
"""

from __future__ import annotations

import threading
import time
import wave
from pathlib import Path

BLOCK_FRAMES = 4096  # ~256 ms at 16 kHz


class PlaybackError(RuntimeError):
    """Playback could not start (no audio output, bad file, ...)."""


class AudioPlayer:
    """Play a 16 kHz mono 16-bit WAV file with play/pause/seek."""

    IDLE, PLAYING, PAUSED, ENDED = "idle", "playing", "paused", "ended"

    def __init__(self, stream_factory=None):
        # Test seam: callable(**kwargs) returning an object with
        # start()/stop()/close() and a callback kwarg. Real default
        # is sounddevice.OutputStream.
        self._stream_factory = stream_factory
        self._stream = None
        self._wav_path: Path | None = None
        self._duration = 0.0
        self._state = self.IDLE
        self._position_base = 0.0   # position when the current play began
        self._played_at: float | None = None  # monotonic() at play()
        self._accumulated = 0.0     # seconds played in earlier play runs
        self._lock = threading.Lock()
        self._read_pos = 0          # frames consumed by the callback
        self._wave = None           # open wave handle (streaming reads)
        self._wave_pos = 0          # frames read from the handle so far
        self._finished_notified = False
        self._on_finished = None

    # -- state ----------------------------------------------------------
    @property
    def state(self) -> str:
        return self._state

    @property
    def is_playing(self) -> bool:
        return self._state == self.PLAYING

    @property
    def duration(self) -> float:
        return self._duration

    @property
    def position(self) -> float:
        """Current playback position in seconds (clock-based)."""
        if self._state == self.PLAYING and self._played_at is not None:
            pos = self._position_base + (
                time.monotonic() - self._played_at)
        elif self._state == self.PAUSED:
            pos = self._position_base
        elif self._state == self.ENDED:
            pos = self._duration
        else:
            pos = self._accumulated
        return min(max(0.0, pos), self._duration)

    # -- setup ------------------------------------------------------------
    def load(self, wav_path: str | Path, duration: float | None = None,
             on_finished=None) -> None:
        """Load a WAV cache file. Stops any current playback first."""
        self.stop()
        path = Path(wav_path)
        if not path.exists():
            raise PlaybackError(f"Audio file not found: {path}")
        try:
            with wave.open(str(path), "rb") as w:
                frames = w.getnframes()
                sr = w.getframerate()
                if w.getnchannels() != 1 or w.getsampwidth() != 2:
                    raise PlaybackError(
                        "Playback cache must be 16-bit mono WAV "
                        f"(got {w.getnchannels()} ch, "
                        f"{w.getsampwidth() * 8}-bit).")
                file_duration = frames / sr if sr else 0.0
        except PlaybackError:
            raise
        except Exception as exc:
            raise PlaybackError(f"Could not open {path.name}: {exc}") from exc
        self._wav_path = path
        self._duration = float(duration) if duration else file_duration
        self._on_finished = on_finished
        self._position_base = 0.0
        self._accumulated = 0.0
        self._played_at = None
        self._read_pos = 0
        self._wave_pos = 0
        self._finished_notified = False
        self._state = self.IDLE

    # -- transport ---------------------------------------------------------
    def play(self) -> None:
        """Start (or resume) playback. Raises PlaybackError when no
        audio output is available."""
        if self._wav_path is None:
            raise PlaybackError("Nothing loaded to play.")
        if self._state == self.PLAYING:
            return
        if self._state == self.ENDED or self.position >= self._duration:
            self._position_base = 0.0
            self._accumulated = 0.0
            self._read_pos = 0
            self._finished_notified = False
        stream = self._open_stream()
        self._stream = stream
        self._position_base = self.position
        self._played_at = time.monotonic()
        self._state = self.PLAYING
        try:
            stream.start()
        except Exception as exc:
            self._stream = None
            self._state = self.PAUSED if self._position_base > 0 else self.IDLE
            raise PlaybackError(f"Could not start audio output: {exc}") from exc

    def pause(self) -> None:
        if self._state != self.PLAYING:
            return
        pos = self.position
        self._stop_stream()
        self._position_base = pos
        self._accumulated = pos
        self._played_at = None
        self._state = self.PAUSED

    def stop(self) -> None:
        self._stop_stream()
        self._position_base = 0.0
        self._accumulated = 0.0
        self._played_at = None
        self._read_pos = 0
        if self._wav_path is not None:
            self._state = self.IDLE

    def seek(self, seconds: float) -> float:
        """Jump to ``seconds`` (clamped to [0, duration]). Returns the
        position actually sought to. While playing, playback continues
        from the new position."""
        target = min(max(0.0, float(seconds)), self._duration)
        was_playing = self._state == self.PLAYING
        if was_playing:
            self._stop_stream()
        self._position_base = target
        self._accumulated = target
        self._played_at = time.monotonic() if was_playing else None
        self._read_pos = int(round(target * 16000))
        if was_playing:
            self._stream = self._open_stream()
            self._stream.start()
            self._state = self.PLAYING
        elif self._state == self.ENDED:
            self._state = self.PAUSED if target > 0 else self.IDLE
        return target

    def stop_output(self) -> None:
        """Stop the audio stream without resetting the position
        (called when playback reaches the end of the file — the
        stream cannot be stopped from inside its own callback, so
        the UI poll calls this once the state flips to ENDED)."""
        self._stop_stream()
        if self._state == self.PLAYING:
            self._state = self.ENDED
            self._played_at = None
            self._position_base = self._duration

    # -- internals ---------------------------------------------------------
    def _open_stream(self):
        if self._stream_factory is None:
            try:
                import sounddevice as sd
            except Exception as exc:
                raise PlaybackError(
                    "Audio output is unavailable: PortAudio could not be "
                    f"loaded ({exc}). On Windows it ships with the app; "
                    "on Linux install libportaudio2.") from exc
            factory = sd.OutputStream
        else:
            factory = self._stream_factory
        try:
            # One open handle for the whole play run: the callback reads
            # sequentially from it instead of re-opening the file per block.
            self._wave = wave.open(str(self._wav_path), "rb")
            self._wave.setpos(self._read_pos)
            self._wave_pos = self._read_pos
            return factory(
                samplerate=16000, channels=1, dtype="float32",
                blocksize=BLOCK_FRAMES, callback=self._callback)
        except PlaybackError:
            raise
        except Exception as exc:
            self._close_wave()
            raise PlaybackError(f"Could not open audio output: {exc}") from exc

    def _close_wave(self) -> None:
        handle, self._wave = self._wave, None
        if handle is not None:
            try:
                handle.close()
            except Exception:
                pass

    def _stop_stream(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.stop()
            except Exception:
                pass
            try:
                stream.close()
            except Exception:
                pass
        self._close_wave()

    def _callback(self, outdata, frames, time_info, status):
        """sounddevice output callback: fill `outdata` from the WAV
        cache starting at the current read position."""
        import numpy as np

        if self._wave is None:
            outdata[:] = 0
            return
        try:
            if self._read_pos != self._wave_pos:
                self._wave.setpos(self._read_pos)
                self._wave_pos = self._read_pos
            raw = self._wave.readframes(frames)
        except Exception:
            outdata[:] = 0
            return
        pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        n = len(pcm)
        outdata[:n, 0] = pcm
        if n < frames:
            outdata[n:] = 0
            self._read_pos += n
            self._wave_pos += n
            # End of file: mark ended (the UI poll stops the stream
            # via stop_output()); notify the finished callback once.
            self._state = self.ENDED
            self._played_at = None
            self._position_base = self._duration
            if self._on_finished is not None and not self._finished_notified:
                self._finished_notified = True
                try:
                    self._on_finished()
                except Exception:
                    pass
        else:
            self._read_pos += n
            self._wave_pos += n

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.stop()
        return False
