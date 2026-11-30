from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

import copy
from dataclasses import dataclass, replace
from pathlib import Path
from urllib.parse import urlparse

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.accounts import get_shop_connection, get_valid_access_token
from projects.seller_workspace.services.ebay.client import EbayApiError, EbayClient, EbayConfigurationError
from projects.seller_workspace.services.ebay.config import load_ebay_config
from projects.seller_workspace.services.ebay.discovered_listings import get_discovered_listing
from projects.seller_workspace.services.ebay.inventory_client import EbayInventoryClient
from projects.seller_workspace.services.ebay.listing.description_engine import (
    coerce_description_template,
    render_ebay_description,
    supplier_description_template_for_source,
    with_supplier_owned_description,
)
from projects.seller_workspace.services.ebay.listing.ebay_offer_service import public_listing_url
from projects.seller_workspace.services.ebay.listing.heater_listing_policy import is_heater_product
from projects.seller_workspace.services.ebay.listing.models import (
    AspectProposal,
    CanonicalProduct,
    ListingContractError,
    ListingPreparationRequest,
    ListingProposal,
    SUPPORTED_MARKETPLACES,
)
from projects.seller_workspace.services.ebay.listing.publisher import PublicationDryRun
from projects.seller_workspace.services.ebay.listing.repository import canonical_product_from_stored, create_product_source, get_product_source
from projects.seller_workspace.services.ebay.listing.schema import initialize_listing_regeneration_log_schema
from projects.seller_workspace.services.ebay.listing.url_identity import (
    parse_ebay_listing_url,
    strip_url_query_and_fragment,
)
from projects.seller_workspace.services.ebay.listing.vevor_supplier_layout import supplier_layout_from_payload
from projects.seller_workspace.services.ebay.listing_protection import (
    assert_listings_writable,
    get_blocked_listing_ids,
)
from projects.seller_workspace.services.ebay.listing_routes import get_listing_routes
from projects.seller_workspace.services.ebay.listing_start_time import remember_ebay_listing_start
from projects.seller_workspace.services.ebay.service import get_ebay_marketplace_site_id
from projects.seller_workspace.services.ebay.taxonomy.resolver import LazyTaxonomyResolver

MAX_OLDEST_REGENERABLE = 50


@dataclass(frozen=True)
class RegenerableListing:
    shop_id: int
    ebay_id: str
    marketplace_id: str
    listing_title: str
    listing_url: str
    category_id: str
    category_name: str
    product_id: int
    source_url: str
    source_title: str
    source_reference: str
    api_model: str
    sku: str | None
    offer_id: str | None
    current: dict
    product_draft_id: int | None = None

    def to_dict(self) -> dict:
        return {
            "shopId": self.shop_id,
            "ebayId": self.ebay_id,
            "marketplaceId": self.marketplace_id,
            "listingTitle": self.listing_title,
            "listingUrl": self.listing_url,
            "categoryId": self.category_id,
            "categoryName": self.category_name,
            "productId": self.product_id,
            "productDraftId": self.product_draft_id,
            "sourceUrl": self.source_url,
            "sourceTitle": self.source_title,
            "sourceReference": self.source_reference,
            "apiModel": self.api_model,
            "sku": self.sku,
            "offerId": self.offer_id,
            "currentListing": dict(self.current),
        }


def parse_listing_identity(value: object) -> tuple[str | None, str]:
    """Accept an eBay listing URL or a numeric Item ID."""

    raw = str(value or "").strip()
    if not raw:
        raise ListingContractError("listingUrl or ebayId is required")
    parsed = parse_ebay_listing_url(raw)
    if parsed is not None:
        return parsed
    item_id = raw if raw.isdigit() else ""
    if not item_id:
        raise ListingContractError("not a recognized eBay listing URL or Item ID")
    return None, item_id


def peek_listing_for_regeneration(
    shop_id: int,
    listing_ref: object,
    *,
    database: str | Path = DATABASE,
) -> dict | None:
    """Return a lightweight ownership check without calling the live eBay API."""

    if shop_id <= 0:
        raise ListingContractError("shop_id must be greater than zero")
    try:
        inferred_marketplace, ebay_id = parse_listing_identity(listing_ref)
    except ListingContractError:
        return None
    try:
        supplier = _first_attached_supplier(shop_id, ebay_id, database=database)
    except ListingContractError:
        return None
    if supplier is None:
        return None
    discovered = get_discovered_listing(shop_id, ebay_id, database=database)
    try:
        routes = get_listing_routes(shop_id, [ebay_id], database=database)
    except sqlite3.OperationalError:
        routes = {}
    route = routes.get(ebay_id)
    marketplace_id = (
        (route.marketplace_id if route else "")
        or (discovered.marketplace_id if discovered else "")
        or inferred_marketplace
        or ""
    )
    if marketplace_id and marketplace_id not in SUPPORTED_MARKETPLACES:
        return None
    listing_url = (
        public_listing_url(marketplace_id, ebay_id)
        if marketplace_id
        else f"https://www.ebay.com/itm/{ebay_id}"
    )
    return {
        "ebayId": ebay_id,
        "marketplaceId": marketplace_id,
        "listingUrl": listing_url,
        "listingTitle": (discovered.title if discovered else "") or "",
        "sourceUrl": supplier[1],
        "sourceTitle": supplier[2],
    }


def resolve_listing_for_regeneration(
    shop_id: int,
    listing_ref: object,
    *,
    database: str | Path = DATABASE,
    trading_client=None,
    inventory_client=None,
) -> RegenerableListing:
    """Resolve one shop listing and its first attached supplier product."""

    if shop_id <= 0:
        raise ListingContractError("shop_id must be greater than zero")
    inferred_marketplace, ebay_id = parse_listing_identity(listing_ref)
    supplier = _first_attached_supplier(shop_id, ebay_id, database=database)
    if supplier is None:
        raise ListingContractError(
            "this eBay listing has no attached supplier product; associate a source first"
        )
    discovered = get_discovered_listing(shop_id, ebay_id, database=database)
    if ebay_id in get_blocked_listing_ids(shop_id, [ebay_id], database=database):
        raise ListingContractError("this eBay listing is protected or no longer active; regeneration is blocked")
    try:
        routes = get_listing_routes(shop_id, [ebay_id], database=database)
    except sqlite3.OperationalError:
        routes = {}
    route = routes.get(ebay_id)
    marketplace_id = (
        (route.marketplace_id if route else "")
        or (discovered.marketplace_id if discovered else "")
        or inferred_marketplace
        or ""
    )
    if not marketplace_id:
        raise ListingContractError("unable to determine the listing marketplace")
    if marketplace_id not in SUPPORTED_MARKETPLACES:
        raise ListingContractError(
            f"regeneration currently supports EBAY_FR, EBAY_DE, EBAY_GB and EBAY_US, not {marketplace_id}"
        )
    current = {
        "title": (discovered.title if discovered else "") or "",
        "description": "",
        "images": [],
        "aspects": [],
        "category_id": (discovered.category_id if discovered else "") or "",
        "category_name": (discovered.category_name if discovered else "") or "",
    }
    live = None
    client = trading_client or _trading_client(shop_id, marketplace_id, database=database)
    if client is not None:
        try:
            live = client.get_listing_content(ebay_id)
        except (EbayApiError, EbayConfigurationError):
            live = None
    if live is not None:
        if str(getattr(live, "start_time", "") or "").strip():
            try:
                remember_ebay_listing_start(
                    shop_id,
                    ebay_id,
                    live.start_time,
                    source_api="trading",
                    source_field="Item.ListingDetails.StartTime",
                    marketplace_id=marketplace_id,
                    database=database,
                )
            except (sqlite3.Error, OSError, ValueError):
                pass
        current = {
            "title": live.title,
            "description": live.description_text,
            "images": list(live.images),
            "aspects": [{"name": name, "value": value} for name, value in live.aspects],
            "category_id": live.category_id or current["category_id"],
            "category_name": live.category_name or current["category_name"],
        }
        marketplace_id = marketplace_id
    if (
        route is not None
        and route.api_model == "inventory"
        and route.sku
        and not current.get("images")
    ):
        inventory = inventory_client or _inventory_client(shop_id, database=database)
        if inventory is not None:
            try:
                item_document = inventory.get_inventory_item(route.sku, marketplace_id)
                offer_document = (
                    inventory.get_offer_document(route.offer_id, marketplace_id)
                    if route.offer_id
                    else {}
                )
            except (EbayApiError, EbayConfigurationError):
                item_document, offer_document = {}, {}
            product = item_document.get("product") if isinstance(item_document.get("product"), dict) else {}
            image_values = product.get("imageUrls") if isinstance(product.get("imageUrls"), list) else []
            image_urls = [str(value).strip() for value in image_values if str(value).strip()]
            raw_aspects = product.get("aspects") if isinstance(product.get("aspects"), dict) else {}
            inventory_aspects = []
            for name, values in raw_aspects.items():
                candidates = values if isinstance(values, list) else [values]
                inventory_aspects.extend(
                    {"name": str(name).strip(), "value": str(value).strip()}
                    for value in candidates
                    if str(name).strip() and str(value).strip()
                )
            current = {
                "title": str(product.get("title") or current.get("title") or ""),
                "description": str(
                    offer_document.get("listingDescription")
                    or product.get("description")
                    or current.get("description")
                    or ""
                ),
                "images": image_urls or current.get("images") or [],
                "aspects": inventory_aspects or current.get("aspects") or [],
                "category_id": str(
                    offer_document.get("categoryId") or current.get("category_id") or ""
                ),
                "category_name": str(current.get("category_name") or ""),
            }
    category_id = str(current.get("category_id") or "")
    if not category_id:
        raise ListingContractError("the live listing category is missing; cannot regenerate")
    return RegenerableListing(
        shop_id=shop_id,
        ebay_id=ebay_id,
        marketplace_id=marketplace_id,
        listing_title=str(current.get("title") or (discovered.title if discovered else "") or ""),
        listing_url=public_listing_url(marketplace_id, ebay_id),
        category_id=category_id,
        category_name=str(current.get("category_name") or ""),
        product_id=supplier[0],
        source_url=supplier[1],
        source_title=supplier[2],
        source_reference=supplier[3],
        api_model=(route.api_model if route else "trading"),
        sku=route.sku if route else None,
        offer_id=route.offer_id if route else None,
        current=current,
        product_draft_id=_attached_product_draft_id(
            shop_id,
            supplier[1],
            supplier[3],
            database=database,
        ),
    )


def migrate_attached_product_draft(
    regenerable: RegenerableListing,
    *,
    database: str | Path = DATABASE,
) -> RegenerableListing:
    """Migrate one attached internal product into the canonical assistant schema."""

    if regenerable.product_draft_id:
        return regenerable
    hostname = (urlparse(regenerable.source_url).hostname or "").casefold()
    source_type = "vevor" if "vevor." in hostname else ("amazon" if "amazon." in hostname else "legacy")
    facts = {
        str(item.get("name") or "").strip(): item.get("value")
        for item in regenerable.current.get("aspects", [])
        if isinstance(item, dict) and str(item.get("name") or "").strip()
    }
    raw_payload = {
            "schema_migration": "attached_internal_product",
            "source": "internal_product_and_current_ebay_listing",
    }
    stored = create_product_source(
        raw_payload,
        CanonicalProduct(
            source_type=source_type,
            source_id=regenerable.source_reference or f"legacy-product-{regenerable.product_id}",
            source_url=regenerable.source_url,
            title=regenerable.listing_title or regenerable.source_title,
            description="",
            facts=facts,
            images=tuple(regenerable.current.get("images") or ()),
        ),
        shop_id=regenerable.shop_id,
        marketplace_id=regenerable.marketplace_id,
        database=database,
    )
    return replace(regenerable, product_draft_id=stored.product_draft_id)


def _attached_product_draft_id(
    shop_id: int,
    source_url: str,
    source_reference: str,
    *,
    database: str | Path,
) -> int | None:
    """Resolve the assistant-owned draft matching the internal supplier product."""

    canonical_url = strip_url_query_and_fragment(source_url)
    reference = str(source_reference or "").strip()
    with connect_database(database) as conn:
        try:
            rows = conn.execute(
                """
                SELECT draft.id, capture.sourceUrl, capture.sourceId
                FROM ebayProductDrafts draft
                JOIN ebaySourceCaptures capture ON capture.id = draft.sourceCaptureId
                JOIN ebayProductDraftOwners owner ON owner.productDraftId = draft.id
                WHERE owner.shopId = ?
                ORDER BY draft.id DESC
                """,
                (shop_id,),
            ).fetchall()
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc).lower():
                return None
            raise
    for row in rows:
        stored_url = strip_url_query_and_fragment(str(row[1] or ""))
        stored_reference = str(row[2] or "").strip()
        if canonical_url and stored_url == canonical_url:
            return int(row[0])
        if reference and stored_reference == reference:
            return int(row[0])
    return None


def build_regeneration_listing_request(
    product_draft_id: int,
    regenerable: RegenerableListing,
    taxonomy: LazyTaxonomyResolver,
    *,
    selected_category_id: str | None = None,
    description_template: str = "none",
    database: str | Path = DATABASE,
) -> ListingPreparationRequest:
    """Use the selected category and attach the current listing for comparison."""

    product_source = get_product_source(product_draft_id, database=database)
    if product_source is None:
        raise ListingContractError(f"product draft does not exist: {product_draft_id}")
    source = canonical_product_from_stored(product_source)
    template = supplier_description_template_for_source(source.source_type)
    if template is None:
        template = coerce_description_template(description_template)
    category = taxonomy.confirm_category_leaf(
        regenerable.marketplace_id,
        selected_category_id or regenerable.category_id,
    )
    aspects = taxonomy.get_or_refresh_category_aspects(
        regenerable.marketplace_id, category.category_id
    )
    return ListingPreparationRequest(
        regenerable.marketplace_id,
        source,
        category,
        aspects,
        description_template=template,
        existing_listing=dict(regenerable.current),
    )


def restore_supplier_description_without_ai(
    shop_id: int,
    listing_ref: object,
    product_draft_id: int,
    *,
    database: str | Path = DATABASE,
    trading_client=None,
    inventory_client=None,
) -> dict:
    """Rebuild and write only the supplier HTML description, without an LLM.

    This deliberately reuses the existing supplier-specific renderer so the
    generated markup remains identical to normal publication. The live title,
    category and item specifics are read from eBay and never written.
    """

    regenerable = resolve_listing_for_regeneration(
        shop_id,
        listing_ref,
        database=database,
        trading_client=trading_client,
        inventory_client=inventory_client,
    )
    try:
        selected_draft_id = int(product_draft_id)
    except (TypeError, ValueError) as exc:
        raise ListingContractError("productDraftId must be a positive integer") from exc
    if selected_draft_id <= 0:
        raise ListingContractError("productDraftId must be a positive integer")
    if (
        regenerable.product_draft_id != selected_draft_id
        and not _product_draft_belongs_to_shop(
            selected_draft_id, shop_id, database=database
        )
    ):
        raise ListingContractError(
            "the supplier draft does not belong to the source attached to this listing"
        )
    stored = get_product_source(selected_draft_id, database=database)
    if stored is None:
        raise ListingContractError(f"product draft does not exist: {selected_draft_id}")
    source = canonical_product_from_stored(stored)
    if strip_url_query_and_fragment(source.source_url) != strip_url_query_and_fragment(
        regenerable.source_url
    ):
        raise ListingContractError(
            "the supplier draft does not match the source attached to this listing"
        )
    template = supplier_description_template_for_source(source.source_type)
    if template is None:
        raise ListingContractError(
            f"no deterministic supplier description template exists for {source.source_type}"
        )
    current = regenerable.current
    aspects = tuple(
        AspectProposal(
            name=str(item.get("name") or "").strip(),
            value=str(item.get("value") or "").strip(),
            evidence="live eBay value preserved",
        )
        for item in current.get("aspects") or ()
        if isinstance(item, dict)
        and str(item.get("name") or "").strip()
        and str(item.get("value") or "").strip()
    )
    live_images = tuple(
        str(url).strip() for url in current.get("images") or () if str(url).strip()
    )
    proposal = with_supplier_owned_description(
        ListingProposal(
            title=str(
                current.get("title") or regenerable.listing_title or source.title
            ).strip(),
            description="",
            aspects=aspects,
            images=(),
            primary_image="",
        ),
        source,
    )
    description = render_ebay_description(
        proposal,
        template_name=template,
        image_urls=live_images,
        video_urls=source.videos,
        marketplace_id=regenerable.marketplace_id,
        supplier_layout=supplier_layout_from_payload(stored.canonical_payload),
        category_id=regenerable.category_id,
        enforce_heater_policy=is_heater_product(source),
    ).strip()
    if not description:
        raise ListingContractError("the deterministic supplier description is empty")

    active_trading = trading_client
    active_inventory = inventory_client
    if regenerable.api_model == "inventory":
        active_inventory = active_inventory or _inventory_client(shop_id, database=database)
        if active_inventory is None:
            raise ListingContractError("eBay Inventory API is not connected for this shop")
    else:
        active_trading = active_trading or _trading_client(
            shop_id, regenerable.marketplace_id, database=database
        )
        if active_trading is None:
            raise ListingContractError("eBay Trading API is not connected for this shop")

    assert_listings_writable(shop_id, [regenerable.ebay_id], database=database)
    apply_listing_description_revision(
        api_model=regenerable.api_model,
        ebay_id=regenerable.ebay_id,
        marketplace_id=regenerable.marketplace_id,
        description=description,
        offer_id=regenerable.offer_id,
        inventory_client=active_inventory,
        trading_client=active_trading,
    )
    if regenerable.api_model == "inventory":
        verified = str(
            active_inventory.get_offer_document(
                regenerable.offer_id, regenerable.marketplace_id
            ).get("listingDescription")
            or ""
        ).strip()
    else:
        verified = str(
            active_trading.get_listing_content(regenerable.ebay_id).description_html or ""
        ).strip()
    if verified != description:
        raise ListingContractError(
            "eBay did not apply the deterministic supplier description"
        )
    record_listing_regeneration(
        shop_id,
        regenerable.ebay_id,
        category_id=regenerable.category_id,
        category_name=regenerable.category_name,
        database=database,
    )
    return {
        "ok": True,
        "purpose": "restore_supplier_description",
        "aiUsed": False,
        "shopId": shop_id,
        "ebayId": regenerable.ebay_id,
        "marketplaceId": regenerable.marketplace_id,
        "productDraftId": selected_draft_id,
        "template": template,
        "descriptionBytes": len(description.encode("utf-8")),
        "publicListingUrl": regenerable.listing_url,
    }


def _product_draft_belongs_to_shop(
    product_draft_id: int,
    shop_id: int,
    *,
    database: str | Path,
) -> bool:
    """Allow a refreshed same-source draft while preserving shop isolation."""

    with connect_database(database) as conn:
        try:
            return conn.execute(
                """
                SELECT 1
                FROM ebayProductDraftOwners
                WHERE productDraftId = ? AND shopId = ?
                LIMIT 1
                """,
                (int(product_draft_id), int(shop_id)),
            ).fetchone() is not None
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc).lower():
                return False
            raise


def list_oldest_regenerable_listings(
    shop_id: int,
    *,
    limit: int | None,
    marketplace_id: str | None = None,
    database: str | Path = DATABASE,
) -> list[dict]:
    """Return shop listings with a supplier URL, oldest created/regenerated first."""

    if shop_id <= 0:
        raise ListingContractError("shop_id must be greater than zero")
    count = None
    if limit is not None:
        try:
            count = int(limit)
        except (TypeError, ValueError) as exc:
            raise ListingContractError("limit must be an integer") from exc
        if count < 1 or count > MAX_OLDEST_REGENERABLE:
            raise ListingContractError(f"limit must be between 1 and {MAX_OLDEST_REGENERABLE}")
    selected = str(marketplace_id or "").strip().upper()
    if selected and selected not in SUPPORTED_MARKETPLACES:
        raise ListingContractError(f"unsupported marketplace_id: {selected}")
    initialize_listing_regeneration_log_schema(database=database)
    supported = ", ".join(f"'{marketplace}'" for marketplace in SUPPORTED_MARKETPLACES)
    where = [
        "listing.shopId = ?",
        "listing.ebayId IS NOT NULL",
        "CAST(listing.ebayId AS TEXT) != ''",
        "TRIM(COALESCE(product.url, '')) != ''",
        "discovered.remoteState IN ('active', 'unknown')",
        "discovered.linkStatus != 'ignored'",
        f"discovered.marketplaceId IN ({supported})",
    ]
    params: list[object] = [shop_id]
    if selected:
        where.append("discovered.marketplaceId = ?")
        params.append(selected)
    limit_clause = ""
    if count is not None:
        limit_clause = "LIMIT ?"
        params.append(count)
    with connect_database(database) as conn:
        try:
            rows = conn.execute(
                f"""
                SELECT
                    CAST(listing.ebayId AS TEXT),
                    product.url,
                    COALESCE(product.title, ''),
                    discovered.marketplaceId,
                    COALESCE(discovered.title, product.title, ''),
                    COALESCE(regen.regeneratedAt, discovered.created, 0),
                    regen.regeneratedAt,
                    discovered.created
                FROM listings listing
                JOIN products product ON product.id = listing.productId
                JOIN ebayDiscoveredListings discovered
                    ON discovered.shopId = listing.shopId
                    AND CAST(discovered.ebayId AS TEXT) = CAST(listing.ebayId AS TEXT)
                LEFT JOIN ebayListingRegenerations regen
                    ON regen.shopId = listing.shopId
                    AND regen.ebayId = CAST(listing.ebayId AS TEXT)
                WHERE {' AND '.join(where)}
                ORDER BY COALESCE(regen.regeneratedAt, discovered.created, 0) ASC,
                         CAST(listing.ebayId AS TEXT) ASC
                {limit_clause}
                """,
                params,
            ).fetchall()
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc).lower():
                return []
            raise
    values = []
    for ebay_id, source_url, source_title, marketplace, listing_title, age_at, regenerated_at, created_at in rows:
        market = str(marketplace or selected or "")
        values.append(
            {
                "ebayId": str(ebay_id),
                "listingUrl": public_listing_url(market, str(ebay_id)) if market else "",
                "listingTitle": str(listing_title or ""),
                "sourceUrl": str(source_url or "").strip(),
                "sourceTitle": str(source_title or ""),
                "marketplaceId": market or None,
                "ageAt": int(age_at or 0),
                "lastRegeneratedAt": int(regenerated_at) if regenerated_at else None,
                "createdAt": int(created_at) if created_at else None,
            }
        )
    return values


def record_listing_regeneration(
    shop_id: int,
    ebay_id: str,
    *,
    category_id: str | None = None,
    category_name: str | None = None,
    database: str | Path = DATABASE,
) -> None:
    """Mark a listing regenerated and keep its locally discovered category current."""

    if shop_id <= 0 or not str(ebay_id or "").strip():
        return
    initialize_listing_regeneration_log_schema(database=database)
    with connect_database(database) as conn:
        conn.execute(
            """
            INSERT INTO ebayListingRegenerations (shopId, ebayId, regeneratedAt)
            VALUES (?, ?, strftime('%s', 'now'))
            ON CONFLICT(shopId, ebayId) DO UPDATE SET regeneratedAt = excluded.regeneratedAt
            """,
            (shop_id, str(ebay_id).strip()),
        )
        normalized_category_id = str(category_id or "").strip()
        if normalized_category_id:
            conn.execute(
                """
                UPDATE ebayDiscoveredListings
                SET categoryId = ?, categoryName = ?, updated = strftime('%s', 'now')
                WHERE shopId = ? AND ebayId = ?
                """,
                (
                    normalized_category_id,
                    str(category_name or "").strip(),
                    shop_id,
                    str(ebay_id).strip(),
                ),
            )


def merge_inventory_revision(existing_item: dict, existing_offer: dict, dry_run: PublicationDryRun) -> tuple[dict, dict]:
    """Replace listing content while preserving live price, quantity and policies."""

    item = dict(existing_item) if isinstance(existing_item, dict) else {}
    incoming_item = dict(dry_run.inventory_item_payload)
    if isinstance(item.get("availability"), dict):
        incoming_item["availability"] = item["availability"]
    offer = dict(existing_offer) if isinstance(existing_offer, dict) else {}
    incoming_offer = dict(dry_run.offer_payload)
    for key in (
        "availableQuantity",
        "pricingSummary",
        "listingPolicies",
        "listingDuration",
        "format",
        "marketplaceId",
        "sku",
    ):
        if key in offer:
            incoming_offer[key] = offer[key]
    incoming_offer["listingDescription"] = dry_run.offer_payload.get("listingDescription")
    incoming_offer["sku"] = dry_run.sku
    for key in ("offerId", "status", "listing", "listingStartDate", "listingId"):
        incoming_offer.pop(key, None)
    return incoming_item, incoming_offer


def _category_transition_item(
    existing_item: dict,
    final_item: dict,
    current_listing_aspects=(),
) -> dict:
    """Keep old-category aspects until eBay has accepted the new offer category."""

    transitional = copy.deepcopy(final_item)
    existing_product = existing_item.get("product") if isinstance(existing_item, dict) else None
    final_product = transitional.get("product")
    if not isinstance(existing_product, dict) or not isinstance(final_product, dict):
        return transitional
    existing_aspects = existing_product.get("aspects")
    final_aspects = final_product.get("aspects")
    merged_aspects = (
        copy.deepcopy(existing_aspects) if isinstance(existing_aspects, dict) else {}
    )
    for aspect in current_listing_aspects or ():
        if isinstance(aspect, dict):
            name = str(aspect.get("name") or "").strip()
            value = str(aspect.get("value") or "").strip()
        elif isinstance(aspect, (list, tuple)) and len(aspect) >= 2:
            name = str(aspect[0] or "").strip()
            value = str(aspect[1] or "").strip()
        else:
            continue
        if name and value and name not in merged_aspects:
            merged_aspects[name] = [value]
    if isinstance(final_aspects, dict):
        merged_aspects.update(copy.deepcopy(final_aspects))
    if merged_aspects:
        final_product["aspects"] = merged_aspects
    return transitional


def _remember_offer_start(offer: dict, ebay_id: str, marketplace_id: str) -> None:
    listing = offer.get("listing") if isinstance(offer.get("listing"), dict) else {}
    start_time = str(listing.get("listingStartDate") or "").strip()
    if not start_time:
        return
    try:
        remember_ebay_listing_start(
            _shop_id_for_listing(str(listing.get("listingId") or ebay_id)),
            str(listing.get("listingId") or ebay_id),
            start_time,
            source_api="inventory",
            source_field="listing.listingStartDate",
            marketplace_id=str(offer.get("marketplaceId") or marketplace_id),
            listing_status=str(listing.get("listingStatus") or offer.get("status") or ""),
        )
    except (sqlite3.Error, OSError, ValueError):
        pass


def _shop_id_for_listing(ebay_id: str) -> int:
    with connect_database(DATABASE) as conn:
        row = conn.execute(
            "SELECT shopId FROM ebayDiscoveredListings WHERE ebayId=? LIMIT 1",
            (str(ebay_id),),
        ).fetchone()
    if row is None:
        raise ValueError("listing shop is unknown")
    return int(row[0])


def apply_listing_content_revision(
    *,
    api_model: str,
    ebay_id: str,
    marketplace_id: str,
    sku: str | None,
    offer_id: str | None,
    dry_run: PublicationDryRun,
    inventory_client=None,
    trading_client=None,
    item_location: dict | None = None,
    current_listing_aspects=(),
) -> None:
    """Write regenerated category, title, description, images and aspects onto the live listing."""

    if api_model == "inventory":
        if inventory_client is None or not sku or not offer_id:
            raise ListingContractError("inventory regeneration requires sku, offerId and Inventory client")
        existing_item = inventory_client.get_inventory_item(sku, marketplace_id)
        existing_offer = inventory_client.get_offer_document(offer_id, marketplace_id)
        _remember_offer_start(existing_offer, ebay_id, marketplace_id)
        item_payload, offer_payload = merge_inventory_revision(existing_item, existing_offer, dry_run)
        current_category = str(existing_offer.get("categoryId") or "").strip()
        target_category = str(offer_payload.get("categoryId") or "").strip()
        category_changes = bool(
            current_category and target_category and current_category != target_category
        )
        first_item_payload = (
            _category_transition_item(
                existing_item, item_payload, current_listing_aspects
            )
            if category_changes
            else item_payload
        )
        inventory_client.create_or_replace_inventory_item(
            sku, first_item_payload, marketplace_id
        )
        inventory_client.update_offer(offer_id, offer_payload, marketplace_id)
        if category_changes:
            inventory_client.create_or_replace_inventory_item(
                sku, item_payload, marketplace_id
            )
        return
    if trading_client is None:
        raise ListingContractError("trading regeneration requires a Trading client")
    product = dry_run.inventory_item_payload.get("product") or {}
    aspects = []
    raw_aspects = product.get("aspects") if isinstance(product, dict) else {}
    if isinstance(raw_aspects, dict):
        for name, values in raw_aspects.items():
            if isinstance(values, list) and values:
                aspects.append((str(name), str(values[0])))
    trading_client.revise_fixed_price_content(
        ebay_id,
        category_id=str(dry_run.offer_payload.get("categoryId") or ""),
        title=str(product.get("title") or ""),
        description=str(dry_run.offer_payload.get("listingDescription") or ""),
        image_urls=tuple(product.get("imageUrls") or ()),
        aspects=tuple(aspects),
        item_location=item_location,
    )


def apply_listing_title_revision(
    *,
    api_model: str,
    ebay_id: str,
    marketplace_id: str,
    title: str,
    sku: str | None,
    inventory_client=None,
    trading_client=None,
) -> None:
    """Update only the live title, preserving every other eBay field verbatim."""

    normalized_title = str(title or "").strip()
    if not normalized_title or len(normalized_title) > 80:
        raise ListingContractError("title must contain between 1 and 80 characters")
    if api_model == "inventory":
        if inventory_client is None or not sku:
            raise ListingContractError("inventory title regeneration requires SKU and Inventory client")
        existing_item = inventory_client.get_inventory_item(sku, marketplace_id)
        if not isinstance(existing_item, dict) or not existing_item:
            raise ListingContractError("eBay Inventory item could not be read before title revision")
        item_payload = copy.deepcopy(existing_item)
        product = item_payload.get("product")
        if not isinstance(product, dict):
            product = {}
            item_payload["product"] = product
        product["title"] = normalized_title
        inventory_client.create_or_replace_inventory_item(sku, item_payload, marketplace_id)
        return
    if trading_client is None:
        raise ListingContractError("trading title regeneration requires a Trading client")
    trading_client.revise_fixed_price_title(ebay_id, normalized_title)


def apply_listing_description_revision(
    *,
    api_model: str,
    ebay_id: str,
    marketplace_id: str,
    description: str,
    offer_id: str | None,
    inventory_client=None,
    trading_client=None,
) -> None:
    """Update only the live description, preserving every other eBay field."""

    normalized_description = str(description or "").strip()
    if not normalized_description:
        raise ListingContractError("description must not be empty")
    if api_model == "inventory":
        if inventory_client is None or not offer_id:
            raise ListingContractError(
                "inventory description regeneration requires offerId and Inventory client"
            )
        offer_payload = copy.deepcopy(
            inventory_client.get_offer_document(offer_id, marketplace_id)
        )
        if not offer_payload:
            raise ListingContractError(
                "eBay Inventory offer could not be read before description revision"
            )
        for key in ("offerId", "status", "listing", "listingStartDate", "listingId"):
            offer_payload.pop(key, None)
        offer_payload["listingDescription"] = normalized_description
        inventory_client.update_offer(offer_id, offer_payload, marketplace_id)
        return
    if trading_client is None:
        raise ListingContractError("trading description regeneration requires a Trading client")
    trading_client.revise_fixed_price_description(ebay_id, normalized_description)


def _first_attached_supplier(
    shop_id: int, ebay_id: str, *, database: str | Path
) -> tuple[int, str, str, str] | None:
    with connect_database(database) as conn:
        try:
            row = conn.execute(
                """
                SELECT product.id, product.url, COALESCE(product.title, ''),
                       COALESCE(product.reference, '')
                FROM listings listing
                JOIN products product ON product.id = listing.productId
                WHERE listing.shopId = ? AND CAST(listing.ebayId AS TEXT) = ?
                ORDER BY listing.productId ASC
                LIMIT 1
                """,
                (shop_id, ebay_id),
            ).fetchone()
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc).lower():
                return None
            raise
    if row is None:
        return None
    source_url = str(row[1] or "").strip()
    if not source_url:
        raise ListingContractError("the attached supplier product has no URL")
    return int(row[0]), source_url, str(row[2]), str(row[3])


def _trading_client(shop_id: int, marketplace_id: str, *, database: str | Path):
    try:
        connection = get_shop_connection(shop_id, database=str(database))
    except sqlite3.OperationalError:
        return None
    if connection is None:
        return None
    try:
        site_id = get_ebay_marketplace_site_id(marketplace_id)
    except EbayConfigurationError:
        return None
    config = load_ebay_config(shop_id, site_id)

    def token_provider(force_refresh: bool = False) -> str:
        return get_valid_access_token(shop_id, force_refresh=force_refresh, database=str(database))

    return EbayClient(config, token_provider=token_provider)


def _inventory_client(shop_id: int, *, database: str | Path):
    try:
        connection = get_shop_connection(shop_id, database=str(database))
    except sqlite3.OperationalError:
        return None
    if connection is None:
        return None

    def token_provider(force_refresh: bool = False) -> str:
        return get_valid_access_token(shop_id, force_refresh=force_refresh, database=str(database))

    return EbayInventoryClient(token_provider)


def replace_dry_run_sku(dry_run: PublicationDryRun, sku: str) -> PublicationDryRun:
    offer = dict(dry_run.offer_payload)
    offer["sku"] = sku
    return replace(dry_run, sku=sku, offer_payload=offer)
