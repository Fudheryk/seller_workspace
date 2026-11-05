#!/usr/bin/env python3
"""Reset stale local listing links after the operator confirms an empty eBay shop."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from projects.seller_workspace.core.database import connect_database

ROOT = Path(__file__).resolve().parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from projects.seller_workspace.core.database import DATABASE, sqlite3  # noqa: E402
from projects.seller_workspace.services.ebay.activity import record_activity_event  # noqa: E402
from projects.seller_workspace.services.ebay.accounts import finish_shop_enrollment_discovery  # noqa: E402
from projects.seller_workspace.services.ebay.discovered_listings import purge_ended_listing_references  # noqa: E402
from projects.seller_workspace.services.ebay.listing_protection import REMOTE_ENDED, protect_listing  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shop-id", type=int, required=True)
    parser.add_argument("--audit-json", type=Path, required=True)
    parser.add_argument("--confirm", required=True)
    args = parser.parse_args(argv)
    expected = f"RESET-EMPTY-EBAY-SHOP-{args.shop_id}"
    if args.confirm != expected:
        parser.error(f"confirmation must be {expected}")
    audit = json.loads(args.audit_json.read_text(encoding="utf-8"))
    if int(audit.get("shopId", 0)) != args.shop_id or int(audit.get("remoteActiveCount", -1)) != 0:
        parser.error("audit must confirm this shop with zero remote active listings")

    with connect_database(DATABASE) as conn:
        conn.row_factory = sqlite3.Row
        rows = [dict(row) for row in conn.execute(
            "SELECT * FROM listings WHERE shopId=? ORDER BY CAST(ebayId AS TEXT)",
            (args.shop_id,),
        )]
    ids = [str(row["ebayId"]) for row in rows]
    backup_dir = Path(DATABASE).parent.parent / "runtime/backups/empty-shop-reset"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    backup = backup_dir / f"shop-{args.shop_id}-{stamp}.json"
    backup.write_text(json.dumps({
        "shopId": args.shop_id,
        "createdAt": int(time.time()),
        "audit": audit,
        "listings": rows,
    }, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    for item_id in ids:
        purge_ended_listing_references(
            args.shop_id, item_id, protection_reason=REMOTE_ENDED, database=DATABASE
        )
        protect_listing(
            args.shop_id,
            item_id,
            REMOTE_ENDED,
            source="operator_confirmed_empty_shop",
            details={"emptyShopReset": True, "backup": str(backup.relative_to(ROOT))},
            database=DATABASE,
        )

    summary = {
        "remoteActiveCount": 0,
        "operatorConfirmedEmpty": True,
        "localListingsReset": len(ids),
    }
    finish_shop_enrollment_discovery(
        args.shop_id,
        success=True,
        marketplaces=({"marketplaceId": "EBAY_GB", "ready": False,
                       "missing": ["enabled_inventory_location"]},),
        listing_audit=summary,
        database=DATABASE,
    )
    record_activity_event(
        args.shop_id,
        "association",
        "empty_ebay_shop_reset",
        "Empty eBay shop operational links reset",
        subject_type="shop",
        subject_id=str(args.shop_id),
        marketplace_id="EBAY_GB",
        source="operator_confirmed_empty_shop",
        actor="user",
        before={"localListings": len(ids), "remoteActiveListings": 0},
        after={"localListings": 0, "protectedHistoricalItemIds": len(ids)},
        details={"backup": str(backup.relative_to(ROOT))},
        source_key=f"empty_ebay_shop_reset:{args.shop_id}:{stamp}",
        database=DATABASE,
    )
    print(json.dumps({"shopId": args.shop_id, "reset": len(ids), "backup": str(backup)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
