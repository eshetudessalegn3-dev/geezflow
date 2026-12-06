"""One-time Whisper -> CTranslate2 conversion (Phase 5).

Shook Tiny ships on Hugging Face as a Transformers checkpoint
(``model.safetensors`` + tokenizer files). faster-whisper cannot
load that format — it needs a CTranslate2 directory (``model.bin``
+ ``config.json`` + tokenizer files). The conversion is done with
the official ``ct2-transformers-converter`` tool, which needs
``transformers`` + ``torch``. Those two are deliberately NOT
GeezFlow runtime dependencies (torch alone is ~800 MB): conversion
is a one-time, user-approved setup step, run once per model, and
the converted directory is what the app then loads forever after.

Verified on this machine (2026-12-05, see docs/phase5.md §4)::

    ct2-transformers-converter \\
        --model b1n1yam/shook-tiny-amharic-stage2-polish \\
        --output_dir shook-tiny-ct2 --quantization int8 \\
        --copy_files preprocessor_config.json

Note ``tokenizer.json`` is NOT copied: the Shook Tiny repo has no
``tokenizer.json`` (it ships the slow-tokenizer files instead) and
the converter generates the vocabulary files itself. The result
was a 40.5 MB int8 directory that transcribed a real FLEURS
Amharic clip nearly exactly (raw output in docs/phase5.md).

This module only *describes* and *runs* that step when the tools
are present; :func:`is_conversion_available` is False on a plain
GeezFlow install, and the model manager says so instead of
pretending the conversion happened.
"""

from pathlib import Path

CONVERSION_REQUIREMENTS = "transformers[torch]"


def is_conversion_available() -> bool:
    """True when ct2-transformers-converter + transformers + torch import."""
    try:
        import ctranslate2.converters  # noqa: F401
        import torch  # noqa: F401
        import transformers  # noqa: F401
        return True
    except Exception:
        return False


def conversion_install_hint() -> str:
    return (
        "Conversion needs the one-time setup step (not part of the "
        "normal GeezFlow install):\n"
        "    pip install \"transformers[torch]\" ctranslate2\n"
        "then run:\n"
        "    ct2-transformers-converter --model <repo-or-path> "
        "--output_dir <dir> --quantization int8 "
        "--copy_files preprocessor_config.json"
    )


def convert_whisper_to_ct2(source: str | Path, output_dir: str | Path,
                           quantization: str = "int8") -> Path:
    """Convert a Transformers Whisper checkpoint to CTranslate2 format.

    ``source`` is a Hugging Face repo id or a local directory holding
    the downloaded checkpoint. Returns the output directory.
    Raises RuntimeError when the conversion tools are missing, and
    propagates converter errors unchanged (never a fake success).
    """
    if not is_conversion_available():
        raise RuntimeError(
            "Conversion tools are not installed.\n" + conversion_install_hint())
    from ctranslate2.converters import TransformersConverter

    output_dir = Path(output_dir)
    converter = TransformersConverter(
        model_name_or_path=str(source), quantization=quantization)
    # Shook Tiny has no tokenizer.json in its repo; the converter
    # writes the vocabulary files itself. Only preprocessor_config
    # needs copying.
    converter.convert(str(output_dir), copy_files=["preprocessor_config.json"])
    if not (output_dir / "model.bin").exists():
        raise RuntimeError(
            f"Conversion finished but {output_dir / 'model.bin'} is missing.")
    return output_dir
