#!/usr/bin/env python3
"""Apply the manually audited title corrections through eBay Inventory API."""

from __future__ import annotations

import argparse
import copy
import csv
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from projects.seller_workspace.core.database import DATABASE, connect_database
from projects.seller_workspace.services.ebay.accounts import get_valid_access_token
from projects.seller_workspace.services.ebay.listing.listing_regeneration import (
    apply_listing_title_revision,
    record_listing_regeneration,
)
from projects.seller_workspace.services.ebay.listing.pending_offer_client import (
    EbayPendingOfferClient,
)
from projects.seller_workspace.services.ebay.listing_protection import (
    assert_listings_writable,
)
from projects.seller_workspace.services.ebay.performance_collection import (
    record_listing_observation,
)

DEFAULT_INPUT = Path(__file__).resolve().parents[1] / "exports" / "title_corrections_audited_final.csv"
DEFAULT_RESULTS = Path(__file__).resolve().parents[1] / "exports" / "title_corrections_api_results.csv"


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--results", type=Path, default=DEFAULT_RESULTS)
    parser.add_argument("--execute", action="store_true")
    return parser.parse_args()


def _load_rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        rows = list(csv.DictReader(handle))
    required = {"shop_id", "ebay_listing_id", "titre_proposition"}
    if not rows or not required.issubset(rows[0]):
        raise RuntimeError(f"invalid correction CSV: {path}")
    identities: set[tuple[int, str]] = set()
    for row in rows:
        shop_id = int(row["shop_id"])
        ebay_id = row["ebay_listing_id"].strip()
        title = row["titre_proposition"].strip()
        identity = (shop_id, ebay_id)
        if identity in identities:
            raise RuntimeError(f"duplicate correction: {identity}")
        if not ebay_id.isdigit() or not 1 <= len(title) <= 80:
            raise RuntimeError(f"invalid correction: {identity}, title length={len(title)}")
        identities.add(identity)
    return rows


def _route(shop_id: int, ebay_id: str) -> dict[str, str]:
    with connect_database(DATABASE) as conn:
        row = conn.execute(
            """
            SELECT discovered.marketplaceId, discovered.apiModel, discovered.sku,
                   discovered.remoteState, discovered.linkStatus, product.reference,
                   product.url
            FROM ebayDiscoveredListings discovered
            JOIN listings listing
              ON listing.shopId = discovered.shopId
             AND CAST(listing.ebayId AS TEXT) = discovered.ebayId
            JOIN products product ON product.id = listing.productId
            WHERE discovered.shopId = ? AND discovered.ebayId = ?
            """,
            (shop_id, ebay_id),
        ).fetchone()
    if row is None:
        raise RuntimeError("listing is not linked to an internal supplier product")
    marketplace, api_model, sku, remote_state, link_status, reference, source_url = row
    if api_model != "inventory" or not str(sku or "").strip():
        raise RuntimeError(f"safe title-only route unavailable: apiModel={api_model!r}, sku={sku!r}")
    if remote_state not in {"active", "unknown"} or link_status == "ignored":
        raise RuntimeError(f"listing is not writable: remoteState={remote_state}, linkStatus={link_status}")
    return {
        "marketplace": str(marketplace),
        "sku": str(sku),
        "reference": str(reference or ""),
        "source_url": str(source_url or ""),
    }


def _client(shop_id: int) -> EbayPendingOfferClient:
    def token_provider(force_refresh: bool = False) -> str:
        return get_valid_access_token(
            shop_id,
            force_refresh=force_refresh,
            database=str(DATABASE),
        )

    return EbayPendingOfferClient(token_provider)


def _inventory_title(client: EbayPendingOfferClient, route: dict[str, str]) -> str:
    item = client.get_inventory_item(route["sku"], route["marketplace"])
    product = item.get("product") if isinstance(item, dict) else None
    title = str(product.get("title") or "").strip() if isinstance(product, dict) else ""
    if not title:
        raise RuntimeError("eBay Inventory item has no title")
    return title


def _store_verified_title(shop_id: int, ebay_id: str, before: str, after: str) -> None:
    observed_at = int(time.time())
    record_listing_observation(
        shop_id,
        ebay_id,
        {"title": before},
        observed_at=observed_at,
        source="audited_title_correction_before",
        database=DATABASE,
    )
    record_listing_observation(
        shop_id,
        ebay_id,
        {"title": after},
        observed_at=observed_at + 1,
        source="audited_title_correction_verified",
        database=DATABASE,
    )
    with connect_database(DATABASE) as conn:
        conn.execute(
            """
            UPDATE ebayDiscoveredListings
               SET title = ?, updated = strftime('%s', 'now')
             WHERE shopId = ? AND ebayId = ?
            """,
            (after, shop_id, ebay_id),
        )
    record_listing_regeneration(shop_id, ebay_id, database=DATABASE)


def main() -> int:
    args = _arguments()
    rows = _load_rows(args.input)
    clients: dict[int, EbayPendingOfferClient] = {}
    prepared: list[tuple[dict[str, str], dict[str, str], str]] = []

    # Complete read-only preflight before the first remote write.
    for row in rows:
        shop_id = int(row["shop_id"])
        ebay_id = row["ebay_listing_id"].strip()
        assert_listings_writable(shop_id, [ebay_id], database=DATABASE)
        route = _route(shop_id, ebay_id)
        client = clients.setdefault(shop_id, _client(shop_id))
        before = _inventory_title(client, route)
        prepared.append((row, route, before))

    print(f"preflight_ok={len(prepared)} execute={args.execute}")
    if not args.execute:
        for row, route, before in prepared:
            print(
                f"shop={row['shop_id']} ebay={row['ebay_listing_id']} "
                f"market={route['marketplace']} before={before!r} "
                f"after={row['titre_proposition'].strip()!r}"
            )
        return 0

    results: list[dict[str, str]] = []
    for index, (row, route, before) in enumerate(prepared, start=1):
        shop_id = int(row["shop_id"])
        ebay_id = row["ebay_listing_id"].strip()
        proposed = row["titre_proposition"].strip()
        status = "unchanged"
        error = ""
        verified = before
        try:
            if before != proposed:
                apply_listing_title_revision(
                    api_model="inventory",
                    ebay_id=ebay_id,
                    marketplace_id=route["marketplace"],
                    title=proposed,
                    sku=route["sku"],
                    inventory_client=clients[shop_id],
                )
                verified = _inventory_title(clients[shop_id], route)
                if verified != proposed:
                    raise RuntimeError(
                        f"eBay verification mismatch: expected {proposed!r}, got {verified!r}"
                    )
                status = "updated"
            _store_verified_title(shop_id, ebay_id, before, verified)
        except Exception as exc:
            status = "failed"
            error = str(exc)
        results.append(
            {
                "shop_id": str(shop_id),
                "ebay_listing_id": ebay_id,
                "marketplace_id": route["marketplace"],
                "titre_avant_api": before,
                "titre_apres_api": verified,
                "statut": status,
                "erreur": error,
            }
        )
        print(f"[{index}/{len(prepared)}] shop={shop_id} ebay={ebay_id} {status}{': ' + error if error else ''}")

    args.results.parent.mkdir(parents=True, exist_ok=True)
    with args.results.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(results[0]))
        writer.writeheader()
        writer.writerows(results)
    failed = sum(row["statut"] == "failed" for row in results)
    print(f"updated={sum(row['statut'] == 'updated' for row in results)} unchanged={sum(row['statut'] == 'unchanged' for row in results)} failed={failed}")
    print(args.results)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
