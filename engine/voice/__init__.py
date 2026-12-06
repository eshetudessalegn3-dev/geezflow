"""GeezFlow voice engine (Phase 5): ASR backends, microphone recording,
model store and one-time Whisper conversion.

No model is loaded at import time or at app startup. Importing this
package only defines the interfaces; ``faster-whisper`` itself is
imported lazily inside :meth:`FasterWhisperEngine.load`.
"""

from engine.voice.asr import (
    ASREngine,
    ASRError,
    FasterWhisperEngine,
    ModelNotFoundError,
    TranscriptionResult,
    TranscriptionSegment,
    UnsupportedAudioError,
    create_engine,
)
from engine.voice.model_store import (
    ModelStore,
    ModelStoreError,
    get_model,
    list_models,
    load_registry,
)
from engine.voice.recorder import (
    InputDevice,
    Recorder,
    RecorderError,
    SoundDeviceCapture,
    audio_input_available,
    list_input_devices,
)

__all__ = [
    "ASREngine",
    "ASRError",
    "FasterWhisperEngine",
    "ModelNotFoundError",
    "TranscriptionResult",
    "TranscriptionSegment",
    "UnsupportedAudioError",
    "create_engine",
    "ModelStore",
    "ModelStoreError",
    "get_model",
    "list_models",
    "load_registry",
    "InputDevice",
    "Recorder",
    "RecorderError",
    "SoundDeviceCapture",
    "audio_input_available",
    "list_input_devices",
]
