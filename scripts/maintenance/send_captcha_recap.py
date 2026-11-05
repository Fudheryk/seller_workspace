#!/usr/bin/env python3
from __future__ import annotations

import os
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
os.chdir(PROJECT_ROOT)

from projects.seller_workspace.services.captcha_alerts import flush_captcha_recap  # noqa: E402
from projects.seller_workspace.services.email import _load_env_file  # noqa: E402


def main() -> int:
    _load_env_file(PROJECT_ROOT / "projects" / "infra" / ".env")
    result = flush_captcha_recap()
    print(
        "captcha_recap "
        f"sent={bool(result.get('sent'))} "
        f"kind={result.get('kind') or 'none'} "
        f"pending={int(result.get('pending') or 0)}"
    )
    if result.get("emailError"):
        print(f"captcha_recap error={result['emailError']}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
