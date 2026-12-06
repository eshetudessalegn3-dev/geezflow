# Contributing to GeezFlow

GeezFlow is free and open-source (MIT). Contributions are welcome.

## Rules

1. Work in small phases; do not skip testing. `pytest tests/` must pass.
2. Never add a fake button or a mock result presented as real. If a
   feature is not built yet, label it honestly with the phase that
   builds it.
3. No paid APIs, no mandatory accounts, no bundled unlicensed models.
4. Keep the architecture modular — no single giant file.
5. Keep user data local. Never add analytics, uploads or tracking
   without an explicit, separate discussion.

## Development setup

```bash
python -m venv .venv
.venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
QT_QPA_PLATFORM=offscreen python -m pytest tests/ -v
```
