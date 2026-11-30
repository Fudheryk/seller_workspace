#!/usr/bin/env python3
"""Migrate attached internal products into the canonical eBay assistant schema."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from projects.seller_workspace.core.database import DATABASE, connect_database  # noqa: E402
from projects.seller_workspace.services.ebay.listing.listing_regeneration import (  # noqa: E402
    migrate_attached_product_draft,
    resolve_listing_for_regeneration,
)


class _StoredListingOnly:
    def get_listing_content(self, ebay_id: str):
        del ebay_id
        return None


def _missing_items(database: str | Path, shop_id: int | None) -> list[dict]:
    where = [
        "TRIM(COALESCE(product.url, '')) != ''",
        "discovered.remoteState IN ('active', 'unknown')",
        "discovered.linkStatus != 'ignored'",
        """NOT EXISTS (
            SELECT 1
            FROM ebaySourceCaptures capture
            JOIN ebayProductDrafts draft ON draft.sourceCaptureId = capture.id
            JOIN ebayProductDraftOwners owner ON owner.productDraftId = draft.id
            WHERE owner.shopId = listing.shopId
              AND (capture.sourceUrl = product.url
                   OR (TRIM(COALESCE(product.reference, '')) != ''
                       AND capture.sourceId = product.reference))
        )""",
    ]
    params: list[object] = []
    if shop_id is not None:
        where.append("listing.shopId = ?")
        params.append(shop_id)
    with connect_database(database) as conn:
        rows = conn.execute(
            f"""
            SELECT DISTINCT listing.shopId, CAST(listing.ebayId AS TEXT),
                            product.id, product.url, COALESCE(product.title, '')
            FROM listings listing
            JOIN products product ON product.id = listing.productId
            JOIN ebayDiscoveredListings discovered
              ON discovered.shopId = listing.shopId
             AND CAST(discovered.ebayId AS TEXT) = CAST(listing.ebayId AS TEXT)
            WHERE {' AND '.join(where)}
            ORDER BY listing.shopId, CAST(listing.ebayId AS TEXT)
            """,
            params,
        ).fetchall()
    return [
        {
            "shopId": int(row[0]),
            "ebayId": str(row[1]),
            "productId": int(row[2]),
            "sourceUrl": str(row[3]),
            "sourceTitle": str(row[4]),
        }
        for row in rows
    ]


def _repair_migrated_economics(database: str | Path, shop_id: int | None) -> int:
    params: list[object] = []
    shop_filter = ""
    if shop_id is not None:
        shop_filter = "AND owner.shopId = ?"
        params.append(shop_id)
    repaired = 0
    with connect_database(database) as conn:
        rows = conn.execute(
            f"""
            SELECT DISTINCT capture.id, capture.rawPayloadJson, product.price,
                            discovered.marketplaceId
            FROM ebaySourceCaptures capture
            JOIN ebayProductDrafts draft ON draft.sourceCaptureId = capture.id
            JOIN ebayProductDraftOwners owner ON owner.productDraftId = draft.id
            JOIN products product ON product.url = capture.sourceUrl
            JOIN listings listing
              ON listing.productId = product.id AND listing.shopId = owner.shopId
            JOIN ebayDiscoveredListings discovered
              ON discovered.shopId = listing.shopId
             AND CAST(discovered.ebayId AS TEXT) = CAST(listing.ebayId AS TEXT)
            WHERE capture.rawPayloadJson LIKE '%"schema_migration":"attached_internal_product"%'
              {shop_filter}
            """,
            params,
        ).fetchall()
        for capture_id, raw_json, price, marketplace_id in rows:
            payload = json.loads(raw_json)
            if payload.get("source_price") is not None or not price or float(price) <= 0:
                continue
            payload["source_price"] = float(price)
            payload["source_currency"] = {
                "EBAY_FR": "EUR", "EBAY_DE": "EUR", "EBAY_GB": "GBP", "EBAY_US": "USD",
            }[str(marketplace_id)]
            conn.execute(
                "UPDATE ebaySourceCaptures SET rawPayloadJson=? WHERE id=?",
                (json.dumps(payload, ensure_ascii=False, separators=(",", ":")), capture_id),
            )
            repaired += 1
    return repaired


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", default=str(DATABASE))
    parser.add_argument("--shop-id", type=int)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    items = _missing_items(args.database, args.shop_id)
    migrated = []
    errors = []
    repaired = 0
    if args.apply:
        for item in items:
            try:
                resolved = resolve_listing_for_regeneration(
                    item["shopId"],
                    item["ebayId"],
                    database=args.database,
                    trading_client=_StoredListingOnly(),
                )
                stored = migrate_attached_product_draft(resolved, database=args.database)
                migrated.append({**item, "productDraftId": stored.product_draft_id})
            except Exception as exc:
                errors.append({**item, "error": f"{type(exc).__name__}: {exc}"})
        repaired = _repair_migrated_economics(args.database, args.shop_id)
    report = {
        "mode": "apply" if args.apply else "dry-run",
        "found": len(items),
        "migrated": len(migrated),
        "failed": len(errors),
        "economicFieldsRepaired": repaired,
        "items": migrated if args.apply else items,
        "errors": errors,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
