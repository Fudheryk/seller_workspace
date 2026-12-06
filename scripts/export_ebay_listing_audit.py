#!/usr/bin/env python3
"""Export one shop's live eBay listing content into one audit CSV per category."""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]
WORKSPACE_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def load_env_file(path: Path) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_env_file(PROJECT_ROOT / "projects" / "infra" / ".env")

from projects.seller_workspace.core.database import DATABASE
from projects.seller_workspace.services.ebay.accounts import get_valid_access_token
from projects.seller_workspace.services.ebay.client import EbayClient
from projects.seller_workspace.services.ebay.config import load_ebay_config
from projects.seller_workspace.services.ebay.inventory_client import EbayInventoryClient
from projects.seller_workspace.services.ebay.listing_audit_export import (
    ListingBase,
    ListingContent,
    export_shop_listing_audit,
    load_shop_listings,
)
from projects.seller_workspace.services.ebay.service import get_ebay_marketplace_site_id
from projects.seller_workspace.services.ebay.taxonomy.client import EbayTaxonomyClient
from projects.seller_workspace.services.ebay.taxonomy.repository import TaxonomyRepository
from projects.seller_workspace.services.ebay.taxonomy.resolver import LazyTaxonomyResolver


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("shop_id", type=int, help="internal shop ID")
    parser.add_argument("--output-dir", type=Path, help="destination directory")
    parser.add_argument("--include-ended", action="store_true", help="also export ended listings")
    parser.add_argument("--delay", type=float, default=0.10, help="delay between live eBay reads")
    parser.add_argument(
        "--bulk-page-size", type=int, default=50,
        help="detailed GetSellerList page size (1-200; default: 50)",
    )
    parser.add_argument(
        "--no-bulk", action="store_true",
        help="disable paginated reads and use one GetItem call per listing",
    )
    parser.add_argument(
        "--max-getitem-fallback", type=int, default=25,
        help="abort if the grouped read leaves more listings to read individually (default: 25)",
    )
    parser.add_argument(
        "--progress-every", type=int, default=100,
        help="print progress every N listings; zero disables intermediate output (default: 100)",
    )
    parser.add_argument("--database", type=Path, default=Path(DATABASE))
    return parser.parse_args()


def main() -> int:
    args = arguments()
    if (
        args.shop_id <= 0 or args.delay < 0 or not 1 <= args.bulk_page_size <= 200
        or args.max_getitem_fallback < 0 or args.progress_every < 0
    ):
        raise SystemExit(
            "shop_id must be positive; --delay, --max-getitem-fallback and --progress-every "
            "cannot be negative, "
            "and --bulk-page-size must be 1-200"
        )
    timestamp = time.strftime("%Y%m%d-%H%M%S")
    output_dir = args.output_dir or WORKSPACE_ROOT / "exports" / f"ebay-listing-audit-shop-{args.shop_id}-{timestamp}"
    clients: dict[str, EbayClient] = {}
    inventory_clients: dict[str, EbayInventoryClient] = {}

    def client(marketplace_id: str) -> EbayClient:
        if marketplace_id not in clients:
            site_id = get_ebay_marketplace_site_id(marketplace_id)
            config = load_ebay_config(args.shop_id, site_id)

            def token_provider(force_refresh: bool = False) -> str:
                return get_valid_access_token(
                    args.shop_id, force_refresh=force_refresh, database=str(args.database)
                )

            clients[marketplace_id] = EbayClient(config, token_provider=token_provider)
        return clients[marketplace_id]

    def inventory_client(marketplace_id: str) -> EbayInventoryClient:
        if marketplace_id not in inventory_clients:
            def token_provider(force_refresh: bool = False) -> str:
                return get_valid_access_token(
                    args.shop_id, force_refresh=force_refresh, database=str(args.database)
                )
            inventory_clients[marketplace_id] = EbayInventoryClient(token_provider)
        return inventory_clients[marketplace_id]

    def inventory_aspects(document: dict) -> tuple[tuple[str, str], ...]:
        product = document.get("product")
        raw_aspects = product.get("aspects") if isinstance(product, dict) else None
        if not isinstance(raw_aspects, dict):
            return ()
        values = []
        for name, raw_values in raw_aspects.items():
            if not isinstance(raw_values, list):
                continue
            for value in raw_values:
                normalized = str(value or "").strip()
                if str(name).strip() and normalized:
                    values.append((str(name).strip(), normalized))
        return tuple(values)

    listing_rows = load_shop_listings(
        args.shop_id, include_ended=args.include_ended, database=args.database
    )
    bulk_contents = {}
    inventory_documents = {}
    if listing_rows and not args.no_bulk:
        try:
            values = client(listing_rows[0].marketplace_id).get_active_listing_contents(
                entries_per_page=args.bulk_page_size
            )
            wanted_ids = {listing.ebay_id for listing in listing_rows}
            bulk_contents = {value.item_id: value for value in values if value.item_id in wanted_ids}
            print(
                f"Lecture groupee eBay: {len(bulk_contents)}/{len(listing_rows)} annonces trouvees; "
                f"fallback GetItem pour les absentes.",
                flush=True,
            )
        except Exception as exc:
            raise SystemExit(
                f"Lecture groupee eBay indisponible ({type(exc).__name__}: {exc}). "
                "Export arrete avant tout fallback massif; utiliser --no-bulk explicitement si necessaire."
            ) from exc
        wanted_by_marketplace = {}
        for listing in listing_rows:
            live = bulk_contents.get(listing.ebay_id)
            sku = (live.sku if live is not None else "") or listing.sku
            if sku:
                wanted_by_marketplace.setdefault(listing.marketplace_id, set()).add(sku)
        try:
            for marketplace_id, wanted_skus in sorted(wanted_by_marketplace.items()):
                documents = inventory_client(marketplace_id).get_inventory_items(marketplace_id)
                for document in documents:
                    sku = str(document.get("sku") or "").strip()
                    if sku in wanted_skus:
                        inventory_documents[(marketplace_id, sku)] = document
        except Exception as exc:
            raise SystemExit(
                f"Lecture groupee Inventory eBay indisponible ({type(exc).__name__}: {exc}). "
                "Export arrete avant tout fallback massif."
            ) from exc
        missing = []
        for listing in listing_rows:
            live = bulk_contents.get(listing.ebay_id)
            sku = (live.sku if live is not None else "") or listing.sku
            document = inventory_documents.get((listing.marketplace_id, sku))
            if live is None or document is None or not inventory_aspects(document):
                missing.append(listing)
        print(
            f"Lecture groupee Inventory: {len(listing_rows) - len(missing)}/{len(listing_rows)} "
            "annonces avec caracteristiques; fallback GetItem pour les absentes.",
            flush=True,
        )
        if len(missing) > args.max_getitem_fallback:
            raise SystemExit(
                f"Lecture groupee incomplete: {len(missing)} GetItem seraient necessaires "
                f"(limite {args.max_getitem_fallback}). Export arrete avant le traitement massif; "
                "verifier GetSellerList ou augmenter explicitement --max-getitem-fallback."
            )
    read_stats = {"bulk": 0, "individual": 0}

    def load_live(listing: ListingBase) -> ListingContent:
        live = bulk_contents.get(listing.ebay_id)
        sku = (live.sku if live is not None else "") or listing.sku
        inventory_document = inventory_documents.get((listing.marketplace_id, sku))
        grouped_aspects = inventory_aspects(inventory_document) if inventory_document else ()
        source = "EBAY_LIVE_BULK_INVENTORY"
        if live is None or inventory_document is None or not grouped_aspects:
            live = client(listing.marketplace_id).get_listing_content(listing.ebay_id)
            read_stats["individual"] += 1
            source = "EBAY_LIVE_GET_ITEM"
            if args.delay:
                time.sleep(args.delay)
        else:
            read_stats["bulk"] += 1
        return ListingContent(
            title=live.title,
            category_id=live.category_id or listing.db_category_id,
            category_name=live.category_name or listing.db_category_name,
            description_text=live.description_html,
            aspects=(
                grouped_aspects if grouped_aspects else live.aspects
            ),
            source=source,
        )

    taxonomy = LazyTaxonomyResolver(
        TaxonomyRepository(args.database), EbayTaxonomyClient()
    )

    def progress(index: int, total: int, listing: ListingBase) -> None:
        if not args.progress_every:
            return
        if index not in {1, total} and index % args.progress_every:
            return
        print(
            f"[{index}/{total}] {listing.marketplace_id} {listing.ebay_id} {listing.db_title[:70]}",
            flush=True,
        )

    exports = export_shop_listing_audit(
        args.shop_id,
        output_dir,
        content_loader=load_live,
        taxonomy_loader=taxonomy.get_or_refresh_category_aspects,
        include_ended=args.include_ended,
        database=args.database,
        progress=progress,
    )
    total = sum(item.listing_count for item in exports)
    incomplete = sum(item.incomplete_rows for item in exports)
    print(
        f"Export termine: {total} annonces, {len(exports)} categories, "
        f"{incomplete} lignes incompletes. Lectures groupees: {read_stats['bulk']}; "
        f"GetItem unitaires: {read_stats['individual']}. Dossier: {output_dir.resolve()}"
    )
    return 2 if incomplete else 0


if __name__ == "__main__":
    raise SystemExit(main())
