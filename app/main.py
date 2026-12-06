"""GeezFlow entry point.

Run with:  python -m app.main        (from the project root)
or:        python app/main.py
"""

import os
import sys

# Allow running as a plain script: project root on sys.path.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.application import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
