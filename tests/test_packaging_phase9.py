"""Phase 9 packaging tests: PyInstaller spec, Inno Setup script,
Windows-build workflow, version consistency, and the fixture
fetch/generate/skip mechanism.

Headless (QT_QPA_PLATFORM=offscreen). Nothing here builds a
Windows installer — Inno Setup is Windows-only, so the .iss is
checked structurally and the first CI run on windows-latest is
the real validation (see docs/phase9.md §6).
"""

import hashlib
import io
import re
import sys
import urllib.error
import wave
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SPEC = ROOT / "geezflow.spec"
ISS = ROOT / "installer" / "geezflow.iss"
WORKFLOW = ROOT / ".github" / "workflows" / "build-windows.yml"
CI_WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"


def _read_version_from_iss() -> str:
    text = ISS.read_text(encoding="utf-8")
    match = re.search(r'#define MyAppVersion "([^"]+)"', text)
    assert match, "geezflow.iss must define MyAppVersion"
    return match.group(1)


def _workflow_dict(path: Path) -> dict:
    yaml = pytest.importorskip("yaml")
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _workflow_on(data: dict) -> dict:
    # PyYAML reads the `on:` key as boolean True (YAML 1.1).
    return data.get("on", data.get(True, {}))


def _step_texts(job: dict) -> list[str]:
    texts = []
    for step in job.get("steps", []):
        texts.append(str(step.get("name", "")))
        texts.append(str(step.get("run", "")))
        texts.append(str(step.get("uses", "")))
        texts.append(str(step.get("with", "")))
        texts.append(str(step.get("if", "")))
    return texts


# ---------------------------------------------------------------------------
# 1. PyInstaller spec
# ---------------------------------------------------------------------------

def test_spec_exists_and_names_entry_and_app():
    assert SPEC.exists(), "geezflow.spec is missing from the project root"
    text = SPEC.read_text(encoding="utf-8")
    assert "app/main.py" in text, "spec must use app/main.py as the entry point"
    assert '"GeezFlow"' in text, "spec must name the app GeezFlow"


def test_spec_is_windowed():
    text = SPEC.read_text(encoding="utf-8")
    assert "console=False" in text, "the app must be windowed (no console)"


def test_spec_bundles_runtime_data_files():
    text = SPEC.read_text(encoding="utf-8")
    for needed in ("keyboard_layouts/amharic", "phonetic.json",
                   "ui/themes", "model_registry.json",
                   "LICENSE", "README.md"):
        assert needed in text, f"spec must bundle {needed}"


def test_spec_lists_hidden_imports_explicitly():
    text = SPEC.read_text(encoding="utf-8")
    for module in ("PySide6", "faster_whisper", "ctranslate2", "av",
                   "sounddevice", "numpy", "docx"):
        assert module in text, f"spec must list hidden import {module}"


def test_spec_excludes_dev_only_files():
    text = SPEC.read_text(encoding="utf-8")
    assert "tests" in text, "spec must exclude the tests/ tree"
    # No speech model is ever bundled: the only models entry is
    # the registry catalogue, never a model directory or download.
    assert "model_registry.json" in text
    assert "models/" not in text.replace("models/model_registry.json", ""), \
        "spec must not bundle a models directory (models are downloaded in-app)"


def test_spec_reads_version_from_single_source():
    text = SPEC.read_text(encoding="utf-8")
    assert "app/_version.py" in text or "_version" in text, \
        "the spec must read the version from app/_version.py, not hard-code it"
    assert '"0.1.0"' not in text, "the spec must not hard-code the version"


# ---------------------------------------------------------------------------
# 2. Version consistency
# ---------------------------------------------------------------------------

def test_version_is_one_source_of_truth():
    from app._version import __version__
    from app.configuration import APP_VERSION
    assert __version__ == "0.1.0"
    assert APP_VERSION == __version__
    assert _read_version_from_iss() == __version__, \
        "installer/geezflow.iss MyAppVersion drifted from app/_version.py"


def test_version_display_uses_the_same_version(window):
    from app._version import __version__
    assert __version__ in window.windowTitle()
    settings = window.pages["settings"]
    assert settings.version_label.text() == f"GeezFlow {__version__}"


# ---------------------------------------------------------------------------
# 3. Inno Setup script (structural — the CI run is the real validation)
# ---------------------------------------------------------------------------

def test_iss_has_all_required_sections():
    text = ISS.read_text(encoding="utf-8")
    for section in ("[Setup]", "[Files]", "[Icons]", "[Tasks]", "[Run]",
                    "[Languages]"):
        assert section in text, f"geezflow.iss is missing {section}"


def test_iss_setup_keys():
    text = ISS.read_text(encoding="utf-8")
    assert "AppName={#MyAppName}" in text
    assert "AppVersion={#MyAppVersion}" in text
    assert r"DefaultDirName={autopf}\{#MyAppName}" in text
    assert "LicenseFile=" in text and "LICENSE" in text
    assert "OutputBaseFilename=GeezFlowSetup" in text
    assert "AppPublisher=" in text
    assert "UninstallDisplayIcon={app}\\GeezFlow.exe" in text


def test_iss_files_come_only_from_the_ci_build_output():
    """Every [Files] Source must be a path the CI build produces
    (the PyInstaller dist folder) — never a repo file that is not
    in the bundle, and never a path that does not exist in CI."""
    text = ISS.read_text(encoding="utf-8")
    in_files = False
    sources = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("["):
            in_files = stripped == "[Files]"
            continue
        if in_files and stripped.startswith("Source:"):
            sources.append(stripped.split(";")[0])
    assert sources, "the .iss [Files] section must list at least one Source"
    for source in sources:
        assert r"..\dist\GeezFlow\*" in source, \
            f"unexpected .iss Source (not the CI PyInstaller output): {source}"


def test_iss_has_desktop_and_start_menu_icons_and_postinstall_run():
    text = ISS.read_text(encoding="utf-8")
    assert "{autodesktop}" in text, "missing desktop icon"
    assert "{group}" in text, "missing Start Menu icon"
    assert "desktopicon" in text
    assert "postinstall" in text and "GeezFlow.exe" in text, \
        "missing 'Run GeezFlow' option after install"


# ---------------------------------------------------------------------------
# 4. Workflows
# ---------------------------------------------------------------------------

def test_windows_workflow_parses_and_has_required_triggers():
    data = _workflow_dict(WORKFLOW)
    on = _workflow_on(data)
    assert "main" in str(on.get("push", {}).get("branches", []))
    assert "v*" in str(on.get("push", {}).get("tags", []))
    assert "workflow_dispatch" in on


def test_windows_workflow_builds_on_windows_latest():
    data = _workflow_dict(WORKFLOW)
    job = data["jobs"]["build-windows"]
    assert job["runs-on"] == "windows-latest"
    joined = "\n".join(_step_texts(job))
    for needed in ("actions/checkout@v4", "setup-python",
                   "3.12", "pip install -r requirements.txt",
                   "pytest", "pyinstaller", "geezflow.spec",
                   "innosetup", "ISCC.exe",
                   "upload-artifact", "GeezFlowSetup.exe",
                   "dist/GeezFlow"):
        assert needed in joined, f"workflow is missing step/content: {needed}"
    assert "refs/tags/v" in joined, "release step must be gated on v* tags"


def test_windows_workflow_pins_pyinstaller():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert re.search(r"pyinstaller==\d+\.\d+\.\d+", text), \
        "PyInstaller must be pinned in the workflow"


def test_ci_workflow_still_runs_tests_and_smoke():
    data = _workflow_dict(CI_WORKFLOW)
    job = data["jobs"]["test"]
    joined = "\n".join(_step_texts(job))
    assert "pytest" in joined
    assert "smoke_run.py" in joined
    assert "libegl1" in joined


def test_requirements_has_no_build_tools():
    text = (ROOT / "requirements.txt").read_text(encoding="utf-8").lower()
    assert "pyinstaller" not in text, \
        "PyInstaller is a build tool, not a runtime dep"
    assert "inno" not in text


# ---------------------------------------------------------------------------
# 5. Fixture helper: download (mocked), generated audio, graceful skip
# ---------------------------------------------------------------------------

def test_fixture_download_mocked_and_verified(tmp_path, monkeypatch):
    """The download path: mocked HTTP bytes are written only after
    size + SHA-256 verification (the constants are re-pointed at a
    small generated WAV so this test needs no real fixture)."""
    import tests.fixtures.fetch_fixtures as fx

    wav = tmp_path / "payload.wav"
    fx.write_tone_wav(wav, duration=1.0)
    payload = wav.read_bytes()
    monkeypatch.setattr(fx, "BASE_WAV_SIZE_BYTES", len(payload))
    monkeypatch.setattr(fx, "BASE_WAV_SHA256",
                        hashlib.sha256(payload).hexdigest())

    class _FakeResponse(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda request, timeout=120.0: _FakeResponse(payload))
    out = fx.ensure_base_wav(tmp_path)
    assert out.read_bytes() == payload
    # Second call reuses the verified file without downloading.
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("must not re-download a verified file")))
    assert fx.ensure_base_wav(tmp_path) == out


def test_fixture_download_rejects_bad_bytes(tmp_path, monkeypatch):
    import tests.fixtures.fetch_fixtures as fx

    def _bad_urlopen(request, timeout=120.0):
        class _FakeResponse(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        return _FakeResponse(b"not the real clip")

    monkeypatch.setattr("urllib.request.urlopen", _bad_urlopen)
    with pytest.raises(fx.FixtureUnavailable):
        fx.ensure_base_wav(tmp_path)


def test_fixture_skip_is_graceful_when_offline(tmp_path, monkeypatch):
    """Offline + absent fixture -> FixtureUnavailable (tests skip
    on this), never a crash and never fake audio."""
    import tests.fixtures.fetch_fixtures as fx

    def _offline(request, timeout=120.0):
        raise urllib.error.URLError("no network in this test")

    monkeypatch.setattr("urllib.request.urlopen", _offline)
    with pytest.raises(fx.FixtureUnavailable):
        fx.ensure_base_wav(tmp_path, allow_download=True)
    with pytest.raises(fx.FixtureUnavailable):
        fx.ensure_base_wav(tmp_path, allow_download=False)


def test_generated_audio_covers_all_formats(tmp_path):
    """Generated tone audio probes/decodes like the real clip's
    shape (7.88 s, real signal) for every format the import
    tests exercise — no download needed."""
    pytest.importorskip("av")
    import tests.fixtures.fetch_fixtures as fx
    from engine.transcription.audio_import import decode_audio, probe_audio

    files = fx.generated_format_files(tmp_path)
    assert set(files) == {"wav", "mp3", "m4a", "flac", "ogg"}
    for key, path in files.items():
        info = probe_audio(path)
        assert abs(info.duration - 7.88) < 0.15, (key, info)
        audio = decode_audio(path)
        assert len(audio) > 120_000
        import numpy as np
        assert float(np.sqrt(np.mean(audio ** 2))) > 0.01


def test_generated_long_wav_matches_x8_plan(tmp_path):
    import tests.fixtures.fetch_fixtures as fx
    from engine.transcription.audio_import import probe_audio

    long_wav = fx.generated_long_wav(tmp_path / "long.wav")
    assert abs(probe_audio(long_wav).duration - 66.54) < 0.15
    with wave.open(str(long_wav), "rb") as w:
        assert w.getframerate() == 44100 and w.getnchannels() == 1


def test_derived_fixtures_rebuilt_from_base(tmp_path):
    """Deriving mp3/m4a/flac/ogg + x8 from a base WAV works with
    the app's own PyAV stack (uses a generated tone WAV as the
    stand-in base so this needs no real fixture)."""
    pytest.importorskip("av")
    import tests.fixtures.fetch_fixtures as fx
    from engine.transcription.audio_import import probe_audio

    base = fx.write_tone_wav(tmp_path / "base.wav", duration=7.88)
    built = fx.derive_derived_fixtures(base, tmp_path)
    assert set(built) == {
        "amharic-fleurs-am001.mp3", "amharic-fleurs-am001.m4a",
        "amharic-fleurs-am001.flac", "amharic-fleurs-am001.ogg",
        "amharic-fleurs-am001-x8.wav",
    }
    for name, path in built.items():
        assert path.exists() and path.stat().st_size > 0, name
        assert abs(probe_audio(path).duration - 7.88) < 0.3 \
            or name.endswith("-x8.wav")


# ---------------------------------------------------------------------------
# 6. Frozen resource paths + gitignore
# ---------------------------------------------------------------------------

def test_resource_path_follows_meipass_when_frozen(monkeypatch, tmp_path):
    """Simulated frozen app: resource_path() must resolve inside
    sys._MEIPASS, not the source tree."""
    from app.paths import resource_path

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert resource_path("ui", "themes") == tmp_path / "ui" / "themes"
    assert resource_path("keyboard_layouts", "amharic", "phonetic.json") == \
        tmp_path / "keyboard_layouts" / "amharic" / "phonetic.json"


def test_resource_path_is_project_root_when_not_frozen():
    from app.paths import resource_path

    assert not getattr(sys, "frozen", False)
    assert resource_path("ui", "themes") == ROOT / "ui" / "themes"
    assert resource_path("models", "model_registry.json").exists()


def test_gitignore_covers_binary_fixtures_and_installer_output():
    text = (ROOT / ".gitignore").read_text(encoding="utf-8")
    for pattern in ("tests/fixtures/*.wav", "tests/fixtures/*.mp3",
                    "tests/fixtures/*.m4a", "tests/fixtures/*.flac",
                    "tests/fixtures/*.ogg", "installer/output/"):
        assert pattern in text, f".gitignore is missing {pattern}"
    assert "geezflow.spec" not in text, \
        "the spec must be committed, not ignored"
