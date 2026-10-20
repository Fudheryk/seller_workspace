#!/usr/bin/env python3
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
os.chdir(PROJECT_ROOT)

def main(argv=None):
    print("Google Sheet catalogue import is retired.", file=sys.stderr)
    return 2

if __name__ == "__main__":
    raise SystemExit(main())
