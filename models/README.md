# GeezFlow models directory

Speech models are **not** bundled with the application. In Phase 5 the
model manager downloads them on demand, with the user's permission,
into the user-data models folder (`%APPDATA%\GeezFlow\models` on
Windows) and records each one in `model_registry.json` (license, size,
RAM, quality).

This directory (the repo copy) holds only the registry and this
README — no model weights live here. Installed models live under
the user's data folder, in per-model subfolders:

- `<model-id>/source/` — the downloaded files, exactly as fetched
  from Hugging Face.
- `<model-id>/ct2/` — the loadable CTranslate2 directory (for
  CTranslate2 models: a copy of the download; for Shook Tiny: the
  result of the one-time `ct2-transformers-converter` step).

See `docs/phase5.md` for the verified model table, including which
models are offered, which are not (and why), and the exact steps to
download a model and try voice typing.
