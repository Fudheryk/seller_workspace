#!/usr/bin/env python3
"""Initialize the web-user and revocable-session tables."""

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from projects.seller_workspace.services.web_auth import initialize_web_auth_schema


def main() -> int:
    initialize_web_auth_schema()
    print("Web authentication schema initialized.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
