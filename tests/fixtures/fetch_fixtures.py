"""Test-audio fixture helper (Phase 9).

Why this file exists: the 6 binary audio fixtures under
``tests/fixtures/`` cannot be pushed to GitHub through the
connector's ``push_files`` tool (UTF-8 files only), so they must
NOT live in the repo as committed binaries. Instead:

* The ONE real-speech clip — the FLEURS Amharic clip ``am-001``
  (7.88 s, 44.1 kHz mono, 695,060 bytes) from the public dataset
  ``addisai/amharic-tts-benchmark`` — is DOWNLOADED on demand
  from its stable, commit-pinned Hugging Face URL and verified
  by size + SHA-256 before use. The URL and checksum were
  verified on 2026-12-05: the downloaded bytes are byte-identical
  to the fixture used in Phases 5–6 (see docs/phase9.md §4).
* The other five fixtures are DERIVED from that base WAV with the
  app's own audio code (PyAV for mp3/m4a/flac/ogg, the stdlib
  ``wave`` module for the x8 long clip) — exactly how Phases 5–6
  produced them (originally with system ffmpeg; PyAV encodes the
  same formats and the derived files pass the same duration /
  codec / RMS assertions).
* Tests that do NOT need real Amharic speech (format import,
  chunking, pipeline, playback, page flows) use GENERATED audio
  instead — a synthetic tone / silence WAV written by the test
  itself — so they never depend on the download at all.

Offline behaviour: when the base WAV is absent AND the network
is unavailable, :func:`ensure_base_wav` raises
:class:`FixtureUnavailable`; tests that genuinely need real
Amharic speech catch it and ``pytest.skip`` with a clear message
instead of failing. No test ever fakes a pass.

Local use: running the suite in this repo with the fixtures
already on disk changes nothing — a present, verified file is
reused and nothing is downloaded.
"""

from __future__ import annotations

import hashlib
import math
import shutil
import tempfile
import urllib.error
import urllib.request
import wave
from pathlib import Path

# ---------------------------------------------------------------------------
# The real Amharic clip (FLEURS am-001, "addis" system, fleurs source)
# ---------------------------------------------------------------------------

BASE_WAV_NAME = "amharic-fleurs-am001.wav"
BASE_WAV_SIZE_BYTES = 695_060
BASE_WAV_SHA256 = (
    "ca0fe591f313b3347ee636cb93ba713ff0cb984c4f8da2d1bda8415076ce9fb7"
)
BASE_WAV_DURATION_SECONDS = 7.88
BASE_WAV_REFERENCE_TEXT = (
    "መናገር ባያስፈልግም የሮማንስ ቋንቋን ካወቁ ፖርቹጋልኛ ለመማር ይቀልዎታል"
)

# Commit-pinned resolve URL (verified 2026-12-05 — the response
# carries X-Repo-Commit: 1da11be640848bcf9b185be68ce52b815be1c865
# and the bytes match BASE_WAV_SHA256 exactly). Pinning the commit
# means the file cannot silently change under us; the ``main``
# URL below is only a fallback if the pinned commit ever disappears.
BASE_WAV_URL = (
    "https://huggingface.co/datasets/addisai/amharic-tts-benchmark"
    "/resolve/1da11be640848bcf9b185be68ce52b815be1c865"
    "/audio/addis/am-001.wav"
)
BASE_WAV_URL_MAIN = (
    "https://huggingface.co/datasets/addisai/amharic-tts-benchmark"
    "/resolve/main/audio/addis/am-001.wav"
)
DATASET_URL = "https://huggingface.co/datasets/addisai/amharic-tts-benchmark"

# Derived fixtures: (filename, av codec name, expected probe codec).
# The x8 long clip is built with the stdlib wave module, not av.
DERIVED_FORMATS = {
    "amharic-fleurs-am001.mp3": ("libmp3lame", "mp3"),
    "amharic-fleurs-am001.m4a": ("aac", "aac"),
    "amharic-fleurs-am001.flac": ("flac", "flac"),
    "amharic-fleurs-am001.ogg": ("libopus", "opus"),
}
LONG_WAV_NAME = "amharic-fleurs-am001-x8.wav"
LONG_WAV_DURATION_SECONDS = 66.54
LONG_WAV_REPEATS = 8
LONG_WAV_GAP_SECONDS = 0.5

FIXTURES_DIR = Path(__file__).resolve().parent


class FixtureUnavailable(RuntimeError):
    """The real Amharic fixture is absent and could not be obtained
    (offline, download failed, or the download failed verification).
    Tests that need real speech must pytest.skip() on this."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _verify_base_wav(path: Path) -> bool:
    """True when the file is the exact FLEURS am-001 clip."""
    try:
        if path.stat().st_size != BASE_WAV_SIZE_BYTES:
            return False
        return _sha256(path) == BASE_WAV_SHA256
    except OSError:
        return False


def _download(url: str, dest: Path, timeout: float = 120.0) -> None:
    request = urllib.request.Request(
        url, headers={"User-Agent": "GeezFlow-test-fixtures/1.0"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        with open(dest, "wb") as fh:
            shutil.copyfileobj(response, fh)


def ensure_base_wav(fixtures_dir: str | Path | None = None,
                    allow_download: bool = True,
                    timeout: float = 120.0) -> Path:
    """Return the path of the verified FLEURS am-001 WAV.

    Reuses a present, verified file (no download). Otherwise
    downloads it from the commit-pinned Hugging Face URL and
    verifies size + SHA-256 before returning it. Raises
    :class:`FixtureUnavailable` when the file is absent and cannot
    be obtained or verified — callers that need real speech must
    skip on this, never fake the audio.
    """
    fixtures_dir = Path(fixtures_dir) if fixtures_dir else FIXTURES_DIR
    fixtures_dir.mkdir(parents=True, exist_ok=True)
    target = fixtures_dir / BASE_WAV_NAME
    if _verify_base_wav(target):
        return target
    if not allow_download:
        raise FixtureUnavailable(
            f"{BASE_WAV_NAME} is missing from {fixtures_dir} and "
            "downloading is disabled (offline run). Fetch it from "
            f"{BASE_WAV_URL} or run the suite once online.")
    last_error: Exception | None = None
    for url in (BASE_WAV_URL, BASE_WAV_URL_MAIN):
        tmp_path = None
        try:
            with tempfile.NamedTemporaryFile(
                    dir=fixtures_dir, prefix=".am001-", suffix=".wav",
                    delete=False) as tmp:
                tmp_path = Path(tmp.name)
            _download(url, tmp_path, timeout=timeout)
            if not _verify_base_wav(tmp_path):
                raise FixtureUnavailable(
                    f"Downloaded {BASE_WAV_NAME} from {url} failed "
                    "verification (size/SHA-256 mismatch) — refusing "
                    "to use it.")
            tmp_path.replace(target)
            return target
        except FixtureUnavailable:
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)
            raise
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            last_error = exc
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)
            continue
    raise FixtureUnavailable(
        f"Could not download {BASE_WAV_NAME} from Hugging Face "
        f"({last_error}); offline and the fixture is absent. "
        "Run the suite once online to fetch it, or skip the "
        "real-audio tests.")


def _encode_with_av(src_wav: Path, dest: Path, codec: str) -> None:
    """Encode a WAV to mp3/m4a/flac/ogg with PyAV (the app's own
    audio stack — av is a runtime dependency).

    Frames are resampled to whatever the encoder requires
    (AAC wants float frames, Opus wants 48 kHz) instead of
    assuming s16/44.1 kHz works for every codec — it does not.
    """
    import av
    from av.audio.resampler import AudioResampler

    # Opus only supports 8/12/16/24/48 kHz; the others take 44.1 kHz.
    rate = 48000 if codec == "libopus" else 44100
    with av.open(str(src_wav)) as in_container:
        in_stream = in_container.streams.audio[0]
        with av.open(str(dest), mode="w") as out_container:
            out_stream = out_container.add_stream(codec, rate=rate)
            ctx = out_stream.codec_context
            resampler = AudioResampler(
                format=ctx.format, layout=ctx.layout,
                rate=ctx.sample_rate)
            for frame in in_container.decode(in_stream):
                for resampled in resampler.resample(frame):
                    for packet in out_stream.encode(resampled):
                        out_container.mux(packet)
            for packet in out_stream.encode(None):
                out_container.mux(packet)


def _build_long_wav(src_wav: Path, dest: Path) -> None:
    """Repeat the clip 8x with 0.5 s silence gaps (66.54 s total),
    exactly as docs/phase6.md §5 describes the x8 fixture."""
    with wave.open(str(src_wav), "rb") as src:
        params = src.getparams()
        frames = src.readframes(src.getnframes())
    gap = b"\x00" * int(params.framerate * LONG_WAV_GAP_SECONDS) \
        * params.nchannels * params.sampwidth
    with wave.open(str(dest), "wb") as out:
        out.setparams(params)
        for i in range(LONG_WAV_REPEATS):
            if i:
                out.writeframes(gap)
            out.writeframes(frames)


def derive_derived_fixtures(base_wav: str | Path,
                            fixtures_dir: str | Path | None = None,
                            force: bool = False) -> dict[str, Path]:
    """Build the mp3/m4a/flac/ogg + x8 fixtures from the base WAV.

    Only missing files are (re)built unless ``force`` is set.
    Returns ``{filename: path}``. Raises
    :class:`FixtureUnavailable` if PyAV is missing (it is a
    runtime dependency, so this should not happen in CI).
    """
    fixtures_dir = Path(fixtures_dir) if fixtures_dir else FIXTURES_DIR
    base_wav = Path(base_wav)
    built: dict[str, Path] = {}
    for name, (codec, _probe_codec) in DERIVED_FORMATS.items():
        dest = fixtures_dir / name
        if not force and dest.exists() and dest.stat().st_size > 0:
            built[name] = dest
            continue
        try:
            _encode_with_av(base_wav, dest, codec)
        except ImportError as exc:
            raise FixtureUnavailable(
                "PyAV (av) is required to derive the audio fixtures "
                f"and is not installed: {exc}") from exc
        built[name] = dest
    long_dest = fixtures_dir / LONG_WAV_NAME
    if force or not long_dest.exists() or long_dest.stat().st_size == 0:
        _build_long_wav(base_wav, long_dest)
    built[LONG_WAV_NAME] = long_dest
    return built


def ensure_all_fixtures(fixtures_dir: str | Path | None = None,
                        allow_download: bool = True) -> dict[str, Path]:
    """Ensure the base WAV (download if needed) + all derived
    fixtures exist; return ``{filename: path}`` for all six."""
    fixtures_dir = Path(fixtures_dir) if fixtures_dir else FIXTURES_DIR
    base = ensure_base_wav(fixtures_dir, allow_download=allow_download)
    derived = derive_derived_fixtures(base, fixtures_dir)
    return {BASE_WAV_NAME: base, **derived}


# ---------------------------------------------------------------------------
# Generated audio — for every test that does NOT need real speech
# ---------------------------------------------------------------------------

def write_tone_wav(path: str | Path, duration: float = BASE_WAV_DURATION_SECONDS,
                   freq: float = 440.0, sample_rate: int = 44100,
                   channels: int = 1, amplitude: float = 0.5) -> Path:
    """Write a synthetic sine-tone WAV (test-generated, never real
    speech). ``channels=2`` reproduces the 44.1 kHz stereo shape
    the Phase 5 resample test needs."""
    import numpy as np

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    n = int(round(duration * sample_rate))
    t = np.arange(n, dtype=np.float64) / sample_rate
    mono = (amplitude * np.sin(2.0 * math.pi * freq * t)).astype(np.float32)
    pcm = np.clip(mono, -1.0, 1.0)
    pcm16 = (pcm * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        if channels == 1:
            w.writeframes(pcm16.tobytes())
        else:
            interleaved = np.repeat(pcm16, channels)
            w.writeframes(interleaved.tobytes())
    return path


def write_silence_wav(path: str | Path,
                      duration: float = BASE_WAV_DURATION_SECONDS,
                      sample_rate: int = 44100) -> Path:
    """Write a digital-silence WAV (test-generated)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    n = int(round(duration * sample_rate))
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(b"\x00" * (n * 2))
    return path


def generated_format_files(directory: str | Path,
                           duration: float = BASE_WAV_DURATION_SECONDS
                           ) -> dict[str, Path]:
    """Generate a tone WAV + its mp3/m4a/flac/ogg encodings in
    ``directory`` (all synthetic tone, no real speech). Returns
    ``{"wav"|"mp3"|"m4a"|"flac"|"ogg": path}``. The tone is loud
    enough (RMS ~0.35) to pass the tests' 'real signal, not
    silence' assertions."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    wav = write_tone_wav(directory / "tone.wav", duration=duration)
    files: dict[str, Path] = {"wav": wav}
    for name, (codec, _probe) in DERIVED_FORMATS.items():
        suffix = Path(name).suffix.lstrip(".")
        dest = directory / f"tone.{suffix}"
        _encode_with_av(wav, dest, codec)
        files[suffix] = dest
    return files


def generated_long_wav(path: str | Path,
                       duration: float = LONG_WAV_DURATION_SECONDS,
                       freq: float = 440.0) -> Path:
    """Generate a long tone WAV (default 66.54 s — the same length
    and chunk plan as the real x8 fixture) for pipeline/chunking
    tests that need duration, not speech."""
    return write_tone_wav(path, duration=duration, freq=freq)
