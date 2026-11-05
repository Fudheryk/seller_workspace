#!/usr/bin/env python3
"""Remove known listing links recreated by the retired Google Sheet importer."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from projects.seller_workspace.core.database import connect_database

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from projects.seller_workspace.core.database import DATABASE, sqlite3  # noqa: E402
from projects.seller_workspace.services.ebay.activity import record_activity_event  # noqa: E402
from projects.seller_workspace.services.ebay.discovered_listings import (  # noqa: E402
    purge_ended_listing_references,
)
from projects.seller_workspace.services.ebay.listing_protection import REMOTE_ENDED  # noqa: E402

ENDED_LISTINGS = {
    "395719039544": "EBAY_DE",
    "395719540377": "EBAY_DE",
    "395730470955": "EBAY_DE",
    "395733796876": "EBAY_DE",
    "395736678779": "EBAY_DE",
    "395736733588": "EBAY_DE",
    "395736758057": "EBAY_DE",
    "395736774912": "EBAY_DE",
    "395736969805": "EBAY_DE",
    "395739913962": "EBAY_DE",
    "396640865643": "EBAY_GB",
    "396641033961": "EBAY_GB",
    "396641070508": "EBAY_GB",
}


def _matching_rows(database: Path, shop_id: int, ebay_ids: set[str]) -> dict[str, list[dict]]:
    snapshot: dict[str, list[dict]] = {}
    with connect_database(database) as conn:
        conn.row_factory = sqlite3.Row
        tables = [
            str(row[0])
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            if not str(row[0]).startswith("sqlite_")
        ]
        placeholders = ",".join("?" for _ in ebay_ids)
        for table in tables:
            columns = {
                str(row[1]) for row in conn.execute(f'PRAGMA table_info("{table}")')
            }
            id_column = "ebayId" if "ebayId" in columns else None
            if id_column is None or "shopId" not in columns:
                continue
            rows = conn.execute(
                f'SELECT * FROM "{table}" WHERE shopId=? '
                f'AND CAST("{id_column}" AS TEXT) IN ({placeholders})',
                (shop_id, *sorted(ebay_ids)),
            ).fetchall()
            if rows:
                snapshot[table] = [dict(row) for row in rows]
    return snapshot


def run(*, shop_id: int, apply: bool, database: Path = Path(DATABASE)) -> dict:
    ids = set(ENDED_LISTINGS)
    before = _matching_rows(database, shop_id, ids)
    current = {
        str(row["ebayId"]): dict(row)
        for row in before.get("listings", [])
    }
    result = {"shopId": shop_id, "matchedListings": len(current), "applied": False}
    if not apply:
        result["ebayIds"] = sorted(current)
        return result

    backup_dir = database.parent.parent / "runtime" / "backups" / "legacy-sheet-cleanup"
    backup_dir.mkdir(parents=True, exist_ok=True)
    timestamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    backup_path = backup_dir / f"shop-{shop_id}-ended-listings-{timestamp}.json"
    backup_path.write_text(
        json.dumps(
            {
                "createdAt": int(time.time()),
                "database": str(database),
                "shopId": shop_id,
                "ebayIds": sorted(ids),
                "tables": before,
            },
            ensure_ascii=False,
            indent=2,
            default=str,
        ),
        encoding="utf-8",
    )

    purged = []
    for ebay_id, marketplace_id in ENDED_LISTINGS.items():
        row = current.get(ebay_id)
        purge_result = purge_ended_listing_references(
            shop_id,
            ebay_id,
            protection_reason=REMOTE_ENDED,
            database=database,
        )
        record_activity_event(
            shop_id,
            "association",
            "legacy_sheet_listing_recurrence_removed",
            "Ended listing recreated by legacy spreadsheet removed",
            subject_type="ebay_listing",
            subject_id=ebay_id,
            marketplace_id=marketplace_id,
            source="legacy_sheet_cleanup",
            before={"listing": row} if row else None,
            after={"operationalReferences": 0, "protection": REMOTE_ENDED},
            details={
                "cause": "legacy_google_sheet_import",
                "backup": str(backup_path.relative_to(PROJECT_ROOT)),
                "deleted": purge_result["deleted"],
                "productIds": purge_result["productIds"],
            },
            source_key=f"legacy_sheet_cleanup:{shop_id}:{ebay_id}",
            database=database,
        )
        purged.append(purge_result)
    result.update({"applied": True, "backup": str(backup_path), "purged": purged})
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shop-id", type=int, default=1)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    print(json.dumps(run(shop_id=args.shop_id, apply=args.apply), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
