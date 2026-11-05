#!/usr/bin/env python3
from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from projects.seller_workspace.core.database import connect_database

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
os.chdir(PROJECT_ROOT)

from projects.seller_workspace.core.database import DATABASE, sqlite3  # noqa: E402
from projects.seller_workspace.services.ebay.selling_limit import refresh_ebay_selling_limit  # noqa: E402


def _load_env_file(path: Path) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def active_api_shop_ids(*, database: str | Path = DATABASE, now: int | None = None) -> list[int]:
    current_time = int(time.time()) if now is None else int(now)
    with connect_database(database) as conn:
        rows = conn.execute(
            """SELECT DISTINCT shopAccount.shopId
               FROM shopEbayAccounts shopAccount
               JOIN ebayAccounts account ON account.id=shopAccount.ebayAccountId
               JOIN shopFeatures shopFeature ON shopFeature.shopId=shopAccount.shopId
               JOIN features feature ON feature.id=shopFeature.featureId
               WHERE shopAccount.enabled=1
                 AND shopAccount.updateMode IN ('api', 'both')
                 AND account.status='connected'
                 AND feature.functionName='access'
                 AND shopFeature.start<=? AND shopFeature.end>=?
               ORDER BY shopAccount.shopId""",
            (current_time, current_time),
        ).fetchall()
    return [int(row[0]) for row in rows]


def main() -> int:
    _load_env_file(PROJECT_ROOT / "projects" / "infra" / ".env")
    failures = 0
    for shop_id in active_api_shop_ids():
        result = refresh_ebay_selling_limit(shop_id, force=True)
        limit_error = result["ebayLimit"].get("lastError")
        usage_error = result["usage"].get("lastError")
        if limit_error or usage_error:
            failures += 1
            print(f"shop {shop_id}: limit refresh failed: {limit_error or usage_error}")
        else:
            print(
                f"shop {shop_id}: {result['usage']['amountUsed']} {result['currency']} used; "
                f"{result['usage']['quantityRemaining']} items remaining"
            )
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
