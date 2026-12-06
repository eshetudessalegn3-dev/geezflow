"""Microphone recording for GeezFlow voice typing (Phase 5).

Two layers:

* :class:`Recorder` — the pure state machine (idle / recording /
  paused / stopped / cancelled) plus the captured samples. It owns
  no audio hardware and no Qt, so it is unit-tested without a
  microphone. Transitions:

  - ``start()``: idle -> recording (raises :class:`RecorderError`
    unless idle).
  - ``pause()``: recording -> paused; ``resume()``: paused ->
    recording. Pausing actually pauses capture: while paused no
    frames are appended (the stream keeps running but frames are
    dropped, or the stream is stopped — see :class:`SoundDeviceCapture`).
  - ``stop()``: recording/paused -> stopped; the captured samples are
    kept and the caller writes them to a WAV file for transcription.
  - ``cancel()``: recording/paused -> idle; the captured samples are
    discarded and no file is written. Cancelling never deletes a
    previously transcribed result.

* :class:`SoundDeviceCapture` — the ``sounddevice`` (PortAudio) input
  stream that feeds a :class:`Recorder`. ``sounddevice`` is imported
  lazily: on a machine without PortAudio (this Linux VM before
  ``libportaudio2`` was installed; any machine without an audio
  stack) the import raises and :func:`list_input_devices` / capture
  report "no microphone" instead of crashing. On Windows the
  sounddevice wheel bundles PortAudio, so no system install is
  needed there — that is still UNVERIFIED on Windows (no Windows
  run has happened yet).

Recording is always 16 kHz mono 16-bit — the format the ASR engine
consumes — so no resampling step sits between the microphone and
the model.

Phase 8: numpy is imported lazily (see engine/voice/audio.py) —
this module must not pull it in at import time, so app startup
stays light. ``np`` below is only a typing import plus local
imports inside the methods that actually touch samples.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np

from engine.voice.audio import TARGET_SR, rms_level

SAMPLE_RATE = TARGET_SR
CHANNELS = 1
FRAME_SIZE = 1024  # samples per callback chunk (~64 ms at 16 kHz)


class RecorderError(RuntimeError):
    """Invalid recorder transition or unavailable audio input."""


@dataclass
class InputDevice:
    index: int
    name: str
    channels: int
    default_samplerate: float

    def __str__(self) -> str:  # shown in the microphone selector
        return f"{self.name} ({self.channels} ch)"


def list_input_devices() -> list[InputDevice]:
    """List real audio input devices, or [] when there are none.

    Returns [] (never raises) when sounddevice/PortAudio is missing
    or no input device exists — the UI shows the "no microphone"
    error state from that, it never invents a device.
    """
    try:
        import sounddevice as sd
    except Exception:
        return []
    try:
        devices = sd.query_devices()
    except Exception:
        return []
    out: list[InputDevice] = []
    for i, dev in enumerate(devices):
        try:
            if dev.get("max_input_channels", 0) > 0:
                out.append(InputDevice(
                    index=i,
                    name=str(dev.get("name", f"Input {i}")),
                    channels=int(dev["max_input_channels"]),
                    default_samplerate=float(
                        dev.get("default_samplerate", SAMPLE_RATE)),
                ))
        except Exception:
            continue
    return out


def audio_input_available() -> bool:
    """True when sounddevice imports and PortAudio initialises."""
    try:
        import sounddevice as sd
        sd.query_devices()
        return True
    except Exception:
        return False


class Recorder:
    """Recording state machine + sample buffer (no hardware, no Qt)."""

    IDLE, RECORDING, PAUSED, STOPPED = "idle", "recording", "paused", "stopped"

    def __init__(self):
        self.state = self.IDLE
        self._chunks: list[np.ndarray] = []
        self._lock = threading.Lock()
        self._started_at: float | None = None
        self._paused_total = 0.0
        self._paused_at: float | None = None
        self._level = 0.0  # RMS of the most recent chunk, 0..1

    # -- state ---------------------------------------------------------
    @property
    def is_recording(self) -> bool:
        return self.state == self.RECORDING

    @property
    def is_paused(self) -> bool:
        return self.state == self.PAUSED

    @property
    def level(self) -> float:
        """Live input level (RMS of the latest chunk); 0 when not recording."""
        return self._level if self.state == self.RECORDING else 0.0

    @property
    def elapsed(self) -> float:
        """Seconds of *recorded* audio (paused time excluded)."""
        if self._started_at is None:
            return 0.0
        if self.state == self.PAUSED and self._paused_at is not None:
            return self._paused_at - self._started_at - self._paused_total
        if self.state in (self.RECORDING, self.PAUSED):
            return time.monotonic() - self._started_at - self._paused_total
        return self.duration

    @property
    def duration(self) -> float:
        with self._lock:
            n = sum(len(c) for c in self._chunks)
        return n / SAMPLE_RATE

    @property
    def sample_count(self) -> int:
        with self._lock:
            return sum(len(c) for c in self._chunks)

    def start(self) -> None:
        if self.state != self.IDLE:
            raise RecorderError(f"Cannot start while {self.state}")
        self._chunks = []
        self._level = 0.0
        self._paused_total = 0.0
        self._paused_at = None
        self._started_at = time.monotonic()
        self.state = self.RECORDING

    def pause(self) -> None:
        if self.state != self.RECORDING:
            raise RecorderError(f"Cannot pause while {self.state}")
        self._paused_at = time.monotonic()
        self.state = self.PAUSED

    def resume(self) -> None:
        if self.state != self.PAUSED:
            raise RecorderError(f"Cannot resume while {self.state}")
        if self._paused_at is not None:
            self._paused_total += time.monotonic() - self._paused_at
        self._paused_at = None
        self.state = self.RECORDING

    def stop(self) -> np.ndarray:
        """Finalise: return the captured samples; state -> stopped."""
        if self.state not in (self.RECORDING, self.PAUSED):
            raise RecorderError(f"Cannot stop while {self.state}")
        self.state = self.STOPPED
        return self.samples()

    def cancel(self) -> None:
        """Discard the recording; state -> idle, samples dropped."""
        if self.state not in (self.RECORDING, self.PAUSED):
            raise RecorderError(f"Cannot cancel while {self.state}")
        with self._lock:
            self._chunks = []
        self._level = 0.0
        self._started_at = None
        self._paused_at = None
        self._paused_total = 0.0
        self.state = self.IDLE

    def reset(self) -> None:
        """Back to idle (after stop, or to start a fresh recording)."""
        with self._lock:
            self._chunks = []
        self._level = 0.0
        self._started_at = None
        self._paused_at = None
        self._paused_total = 0.0
        self.state = self.IDLE

    # -- capture --------------------------------------------------------
    def feed(self, chunk: np.ndarray) -> bool:
        """Append one chunk of mono float32 audio. Returns False when
        the chunk was dropped (not recording — e.g. paused)."""
        if self.state != self.RECORDING:
            return False
        import numpy as np

        chunk = np.asarray(chunk, dtype=np.float32).reshape(-1)
        if len(chunk) == 0:
            return True
        with self._lock:
            self._chunks.append(chunk.copy())
        self._level = rms_level(chunk)
        return True

    def samples(self) -> np.ndarray:
        import numpy as np

        with self._lock:
            if not self._chunks:
                return np.zeros(0, dtype=np.float32)
            return np.concatenate(self._chunks).astype(np.float32)


class SoundDeviceCapture:
    """Feeds a :class:`Recorder` from a real microphone via sounddevice.

    The stream is created on ``start()`` and closed on ``stop()`` /
    ``__exit__``. While the recorder is paused the stream keeps
    running but :meth:`Recorder.feed` drops the frames, so pause
    really does pause capture. Any PortAudio error (no device,
    permission denied, device busy) raises :class:`RecorderError`
    with the underlying message — the UI shows it verbatim and the
    recording is not pretended to have happened.
    """

    def __init__(self, recorder: Recorder, device: int | None = None,
                 stream_factory=None):
        self.recorder = recorder
        self.device = device
        # Test seam: a callable(**kwargs) returning an object with
        # start()/stop()/close() and a callback kwarg. Real default
        # is sounddevice.InputStream.
        self._stream_factory = stream_factory
        self._stream = None

    def _callback(self, indata, frames, time_info, status):
        if status is not None:
            # xruns / overflow: keep recording, do not crash on them.
            pass
        import numpy as np

        chunk = np.asarray(indata, dtype=np.float32).reshape(-1)
        self.recorder.feed(chunk)

    def start(self) -> None:
        if self._stream_factory is None:
            try:
                import sounddevice as sd
            except Exception as exc:
                raise RecorderError(
                    "Microphone support is unavailable: PortAudio could "
                    f"not be loaded ({exc}). On Windows this ships with "
                    "the app; on Linux install libportaudio2.") from exc
            factory = sd.InputStream
        else:
            factory = self._stream_factory
        try:
            self._stream = factory(
                samplerate=SAMPLE_RATE, channels=CHANNELS,
                dtype="float32", blocksize=FRAME_SIZE,
                device=self.device, callback=self._callback)
            self._stream.start()
        except Exception as exc:
            self._stream = None
            raise RecorderError(f"Could not open the microphone: {exc}") from exc

    def stop(self) -> None:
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

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *exc):
        self.stop()
        return False
