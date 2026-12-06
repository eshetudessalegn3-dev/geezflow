"""Model store: the catalogue + download/install/select logic (Phase 5).

The catalogue lives in ``models/model_registry.json`` (repo file,
verified entries only — see docs/phase5.md for the verification
table). Installed models live in the *user-data* models folder
(``%APPDATA%\\GeezFlow\\models`` on Windows), never next to the
program. Nothing is downloaded without the user pressing Download,
nothing is bundled with the installer, and only the active model
is ever loaded — and only when transcription actually runs.

Download is resumable: a partial file is resumed with an HTTP
``Range`` request when the server supports it, and the download can
be interrupted (the stop flag / thread) and resumed later. Progress
is reported as (bytes_done, bytes_total) through a callback.

Statuses (per model id):
  ``not-downloaded`` — nothing on disk yet.
  ``downloaded``     — source files on disk, but not yet usable by
                       the ASR backend (Transformers checkpoint
                       awaiting its one-time CTranslate2 conversion).
  ``installed``      — a CTranslate2 directory is on disk and the
                       backend can load it.
  ``active``         — installed AND selected as the active model
                       (``voice_model`` setting).

``downloaded`` vs ``installed`` is the honest distinction this
phase needs: downloading Shook Tiny's Transformers files does not
by itself make it loadable, and the UI must say so.
"""

import json
import shutil
import threading
import urllib.request
from pathlib import Path

from app.paths import resource_path

REGISTRY_PATH = resource_path("models", "model_registry.json")


class ModelStoreError(RuntimeError):
    pass


def load_registry(path: Path | None = None) -> dict:
    """Load the model catalogue. Raises ModelStoreError on bad JSON."""
    path = Path(path) if path else REGISTRY_PATH
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ModelStoreError(f"Could not read model registry {path}: {exc}") from exc
    if not isinstance(data, dict) or "models" not in data:
        raise ModelStoreError(f"Model registry {path} has no 'models' list.")
    return data


def list_models(path: Path | None = None) -> list[dict]:
    return load_registry(path).get("models", [])


def get_model(model_id: str, path: Path | None = None) -> dict | None:
    for entry in list_models(path):
        if entry.get("id") == model_id:
            return entry
    return None


class ModelStore:
    """Installed-model state under a user-data models directory."""

    def __init__(self, models_dir: str | Path, registry_path: Path | None = None):
        self.models_dir = Path(models_dir)
        self.models_dir.mkdir(parents=True, exist_ok=True)
        self.registry_path = Path(registry_path) if registry_path else REGISTRY_PATH
        self._downloads: dict[str, threading.Event] = {}

    # -- paths ----------------------------------------------------------
    def source_dir(self, model_id: str) -> Path:
        """Where the downloaded source files live."""
        return self.models_dir / model_id / "source"

    def installed_dir(self, model_id: str) -> Path:
        """Where the loadable (CTranslate2) model directory lives."""
        return self.models_dir / model_id / "ct2"

    # -- status -----------------------------------------------------------
    def status(self, model_id: str) -> str:
        """not-downloaded | downloaded | installed (see module docstring).

        ``active`` is derived by the caller from the ``voice_model``
        setting — the store does not own settings.
        """
        entry = get_model(model_id, self.registry_path)
        if entry is None:
            return "not-downloaded"
        if self._is_installed(entry):
            return "installed"
        if self._is_downloaded(entry):
            return "downloaded"
        return "not-downloaded"

    def _is_downloaded(self, entry: dict) -> bool:
        src = self.source_dir(entry["id"])
        files = entry.get("files", [])
        if not files:
            return False
        return all((src / f["filename"]).exists() for f in files)

    def _is_installed(self, entry: dict) -> bool:
        ct2 = self.installed_dir(entry["id"])
        if entry.get("format") == "ctranslate2":
            # CT2 models install by copying the downloaded files.
            return (ct2 / "model.bin").exists() and (ct2 / "config.json").exists()
        return (ct2 / "model.bin").exists() and (ct2 / "config.json").exists()

    def installed_model_path(self, model_id: str) -> Path | None:
        """Path the ASR backend can load, or None when not installed."""
        if self.status(model_id) != "installed":
            return None
        return self.installed_dir(model_id)

    def downloaded_bytes(self, model_id: str) -> int:
        entry = get_model(model_id, self.registry_path)
        if entry is None:
            return 0
        total = 0
        for f in entry.get("files", []):
            p = self.source_dir(model_id) / f["filename"]
            if p.exists():
                total += p.stat().st_size
        return total

    # -- download -----------------------------------------------------------
    def download(self, model_id: str, progress_cb=None,
                 stop_event: threading.Event | None = None,
                 url_opener=None) -> Path:
        """Download a model's source files (user pressed Download).

        ``url_opener`` is a test seam: a callable(url) returning a
        file-like object with ``read()`` and a ``headers`` mapping
        (defaults to ``urllib.request.urlopen``). Progress callback
        receives ``(done_bytes, total_bytes_or_None)``.
        Returns the source directory. Raises ModelStoreError on
        failure; a partial file is kept on disk so a later Download
        resumes it instead of starting over.
        """
        entry = get_model(model_id, self.registry_path)
        if entry is None:
            raise ModelStoreError(f"Unknown model: {model_id}")
        if not entry.get("offered", True):
            raise ModelStoreError(
                f"Model '{model_id}' is not offered for download: "
                f"{entry.get('not_offered_reason', 'see registry')}")
        files = entry.get("files", [])
        if not files:
            raise ModelStoreError(f"Model '{model_id}' has no download files listed.")
        opener = url_opener or urllib.request.urlopen
        src = self.source_dir(model_id)
        src.mkdir(parents=True, exist_ok=True)
        total_expected = sum(int(f.get("size_bytes", 0) or 0) for f in files) or None
        done = self.downloaded_bytes(model_id)
        stop = stop_event or threading.Event()
        self._downloads[model_id] = stop
        try:
            for f in files:
                done = self._download_one(
                    f, src, opener, progress_cb, stop,
                    done, total_expected)
                if stop.is_set():
                    break
        finally:
            self._downloads.pop(model_id, None)
        if stop.is_set():
            raise ModelStoreError("Download interrupted by the user.")
        if not self._is_downloaded(entry):
            raise ModelStoreError(
                f"Download of '{model_id}' finished but files are incomplete.")
        return src

    def _download_one(self, file_entry: dict, src: Path, opener,
                      progress_cb, stop: threading.Event,
                      done: int, total_expected: int | None) -> int:
        target = src / file_entry["filename"]
        target.parent.mkdir(parents=True, exist_ok=True)
        url = file_entry["url"]
        expected = int(file_entry.get("size_bytes", 0) or 0)
        existing = target.stat().st_size if target.exists() else 0
        if expected and existing >= expected:
            if progress_cb:
                progress_cb(done, total_expected)
            return done
        req = urllib.request.Request(url)
        if existing:
            req.add_header("Range", f"bytes={existing}-")
        try:
            resp = opener(req)
        except Exception as exc:
            raise ModelStoreError(f"Download failed for {url}: {exc}") from exc
        # A server that ignores Range returns 200 with the full file;
        # restart from scratch in that case instead of appending.
        status = getattr(resp, "status", 200)
        mode = "ab" if (existing and status == 206) else "wb"
        if mode == "wb":
            done -= existing
            existing = 0
        try:
            with open(target, mode) as fh:
                while not stop.is_set():
                    chunk = resp.read(1024 * 256)
                    if not chunk:
                        break
                    fh.write(chunk)
                    done += len(chunk)
                    if progress_cb:
                        progress_cb(done, total_expected)
        finally:
            try:
                resp.close()
            except Exception:
                pass
        return done

    def cancel_download(self, model_id: str) -> None:
        event = self._downloads.get(model_id)
        if event is not None:
            event.set()

    # -- install / remove -----------------------------------------------------
    def install(self, model_id: str) -> Path:
        """Make a downloaded model loadable; returns the CT2 directory.

        * CTranslate2-format models: copy the downloaded files into
          the ``ct2`` directory (they already are the loadable form).
        * Transformers-format models: run the one-time conversion
          (see ``engine/voice/convert.py``). Raises ModelStoreError
          with the setup hint when the conversion tools are missing
          — the model stays ``downloaded``, never half-installed.
        """
        entry = get_model(model_id, self.registry_path)
        if entry is None:
            raise ModelStoreError(f"Unknown model: {model_id}")
        if self.status(model_id) == "installed":
            return self.installed_dir(model_id)
        if not self._is_downloaded(entry):
            raise ModelStoreError(
                f"Model '{model_id}' is not downloaded yet — download it first.")
        ct2 = self.installed_dir(model_id)
        if entry.get("format") == "ctranslate2":
            ct2.mkdir(parents=True, exist_ok=True)
            for f in entry.get("files", []):
                shutil.copy2(self.source_dir(model_id) / f["filename"],
                             ct2 / f["filename"])
            if not (ct2 / "model.bin").exists():
                raise ModelStoreError(
                    f"Install of '{model_id}' failed: model.bin missing after copy.")
            return ct2
        # Transformers checkpoint: convert.
        from engine.voice.convert import (
            conversion_install_hint, convert_whisper_to_ct2,
            is_conversion_available)
        if not is_conversion_available():
            raise ModelStoreError(
                f"Model '{model_id}' needs a one-time conversion to "
                "CTranslate2 format before it can be used.\n"
                + conversion_install_hint())
        return convert_whisper_to_ct2(
            self.source_dir(model_id), ct2,
            quantization=entry.get("conversion", {}).get("quantization", "int8"))

    def remove(self, model_id: str) -> bool:
        """Delete a model's downloaded + installed files. Returns False
        when nothing was on disk."""
        removed = False
        for sub in (self.source_dir(model_id), self.installed_dir(model_id)):
            if sub.exists():
                shutil.rmtree(sub)
                removed = True
        parent = self.models_dir / model_id
        if parent.exists() and not any(parent.iterdir()):
            parent.rmdir()
        return removed
