import os
import sys

# Ensure repository root is on sys.path so `src.main` imports cleanly from any CWD.
_REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from src.main import main

if __name__ == "__main__":
    raise SystemExit(main())
