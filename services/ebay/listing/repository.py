from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

import json
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.listing.models import (
    CanonicalProduct,
    ListingContractError,
    PreparedListingDraft,
    SourceAlreadyCapturedError,
    SUPPORTED_MARKETPLACES,
    parse_prepared_listing_draft,
)
from projects.seller_workspace.services.ebay.listing.review import DraftReviewFeedback
from projects.seller_workspace.services.ebay.listing.url_identity import (
    infer_marketplace_from_url,
    known_source_keys,
    strip_url_query_and_fragment,
)
from projects.seller_workspace.services.ebay.llm.base import ListingLlmCallMetadata
from projects.seller_workspace.services.ebay.listing.capture_quality import refresh_capture_would_degrade
from projects.seller_workspace.services.ebay.listing.workflow_payload_compaction import (
    is_compacted_payload,
)


@dataclass(frozen=True)
class StoredListingDraft:
    draft_id: int
    shop_id: int
    marketplace_id: str
    source_id: str
    proposed_snapshot: dict[str, Any]
    current_snapshot: dict[str, Any]
    status: str
    review_count: int
    created: int
    updated: int
    target_ebay_id: str | None = None


@dataclass(frozen=True)
class StoredDraftReviewEvent:
    event_id: int
    draft_id: int
    sequence: int
    reviewer: str
    decision: str
    resulting_status: str
    changes: tuple[dict[str, Any], ...]
    comment: str | None
    created: int


@dataclass(frozen=True)
class StoredProductSource:
    capture_id: int
    product_draft_id: int
    source_type: str
    source_id: str
    source_url: str | None
    raw_payload: dict[str, Any]
    canonical_payload: dict[str, Any]
    status: str
    captured_at: int
    created: int


@dataclass(frozen=True)
class StoredLlmRun:
    run_id: int
    product_draft_id: int
    listing_draft_id: int | None
    step: str
    provider: str
    model: str
    mode: str
    request_hash: str
    response: dict[str, Any]
    response_id: str | None
    input_tokens: int | None
    output_tokens: int | None
    status: str
    created: int


def create_product_source(
    raw_payload: dict[str, Any],
    product: CanonicalProduct,
    *,
    shop_id: int | None = None,
    marketplace_id: str | None = None,
    refresh: bool = False,
    database: str | Path = DATABASE,
) -> StoredProductSource:
    """Persist source evidence and its canonical form before any LLM call."""

    if not isinstance(raw_payload, dict) or not raw_payload:
        raise ListingContractError("raw_payload must be a non-empty object")
    if shop_id is not None and shop_id <= 0:
        raise ListingContractError("shop_id must be greater than zero")
    source_url = strip_url_query_and_fragment(product.source_url) or None
    if source_url != product.source_url:
        product = replace(product, source_url=source_url)
    canonical_payload = {
        "source_type": product.source_type,
        "source_id": product.source_id,
        "source_url": product.source_url,
        "title": product.title,
        "description": product.description,
        "facts": product.facts,
        "images": list(product.images),
        "videos": list(product.videos),
    }
    layout = raw_payload.get("supplier_layout")
    if isinstance(layout, dict) and (layout.get("blocks") or layout.get("specs")):
        canonical_payload["supplier_layout"] = layout
    supplier_text = raw_payload.get("supplier_text")
    if isinstance(supplier_text, str) and supplier_text.strip():
        canonical_payload["supplier_text"] = supplier_text.strip()
    reuse_id = None
    product_draft_id = None
    try:
        with connect_database(database) as conn:
            conn.execute("BEGIN IMMEDIATE")
            if shop_id is not None:
                existing_id = _existing_shop_product_draft_id(
                    conn, shop_id, product, marketplace_id=marketplace_id
                )
                if existing_id is not None:
                    existing_is_linked = _table_exists(conn, "ebayListingDraftSources") and (
                        conn.execute(
                            "SELECT 1 FROM ebayListingDraftSources WHERE productDraftId = ? LIMIT 1",
                            (existing_id,),
                        ).fetchone()
                        is not None
                    )
                    incoming = set(
                        known_source_keys(
                            source_type=product.source_type,
                            source_id=product.source_id,
                            source_url=product.source_url,
                        )
                    )
                    occupied_target = incoming & set(
                        _occupied_source_keys(conn, shop_id, marketplace_id)
                    )
                    if occupied_target:
                        if not refresh:
                            raise SourceAlreadyCapturedError(existing_id)
                        reuse_id = existing_id
                    elif marketplace_id and existing_is_linked and incoming & set(
                        _occupied_source_keys(conn, shop_id)
                    ):
                        # One supplier item may be listed once per marketplace.
                        # Keep independent product/listing lineage for each target.
                        reuse_id = None
                    else:
                        reuse_id = existing_id
                        # A completed/ended generation no longer occupies the
                        # destination. Reusing its stable product identity must
                        # nevertheless refresh the supplier evidence before a
                        # new listing generation is prepared.
                        if existing_is_linked:
                            refresh = True
            if reuse_id is None:
                capture_cursor = conn.execute(
                    """
                    INSERT INTO ebaySourceCaptures (
                        sourceType, sourceId, sourceUrl, rawPayloadJson
                    ) VALUES (?, ?, ?, ?)
                    """,
                    (
                        product.source_type,
                        product.source_id,
                        product.source_url,
                        _encode_json(raw_payload),
                    ),
                )
                if capture_cursor.lastrowid is None:
                    raise ListingContractError("SQLite did not return a source capture ID")
                capture_id = int(capture_cursor.lastrowid)
                draft_cursor = conn.execute(
                    """
                    INSERT INTO ebayProductDrafts (
                        sourceCaptureId, canonicalPayloadJson, status
                    ) VALUES (?, ?, 'CANONICALIZED')
                    """,
                    (capture_id, _encode_json(canonical_payload)),
                )
                if draft_cursor.lastrowid is None:
                    raise ListingContractError("SQLite did not return a product draft ID")
                product_draft_id = int(draft_cursor.lastrowid)
                if shop_id is not None:
                    conn.execute(
                        "INSERT INTO ebayProductDraftOwners (productDraftId, shopId) VALUES (?, ?)",
                        (product_draft_id, shop_id),
                    )
            elif refresh and reuse_id is not None:
                previous = conn.execute(
                    """
                    SELECT c.id, c.rawPayloadJson, p.canonicalPayloadJson
                    FROM ebayProductDrafts p
                    JOIN ebaySourceCaptures c ON c.id = p.sourceCaptureId
                    WHERE p.id = ?
                    """,
                    (reuse_id,),
                ).fetchone()
                degraded = bool(previous) and refresh_capture_would_degrade(
                    _decode_object(previous[1], "rawPayloadJson"),
                    _decode_object(previous[2], "canonicalPayloadJson"),
                    raw_payload,
                    canonical_payload,
                )
                if degraded:
                    product_draft_id = reuse_id
                else:
                    capture_cursor = conn.execute(
                        """
                        INSERT INTO ebaySourceCaptures (
                            sourceType, sourceId, sourceUrl, rawPayloadJson
                        ) VALUES (?, ?, ?, ?)
                        """,
                        (
                            product.source_type,
                            product.source_id,
                            product.source_url,
                            _encode_json(raw_payload),
                        ),
                    )
                    if capture_cursor.lastrowid is None:
                        raise ListingContractError("SQLite did not return a source capture ID")
                    conn.execute(
                        """
                        UPDATE ebayProductDrafts
                        SET sourceCaptureId = ?, canonicalPayloadJson = ?, status = 'CANONICALIZED'
                        WHERE id = ?
                        """,
                        (int(capture_cursor.lastrowid), _encode_json(canonical_payload), reuse_id),
                    )
                    # A refresh replaces the evidence referenced by this stable
                    # product draft. Keep a capture still shared elsewhere, but
                    # do not accumulate an unreferenced copy on every bulk run.
                    if previous:
                        conn.execute(
                            """
                            DELETE FROM ebaySourceCaptures
                            WHERE id = ?
                              AND NOT EXISTS (
                                  SELECT 1 FROM ebayProductDrafts
                                  WHERE sourceCaptureId = ebaySourceCaptures.id
                              )
                            """,
                            (int(previous[0]),),
                        )
                    product_draft_id = reuse_id
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc).lower():
            raise ListingContractError(
                "eBay source schema is missing; run projects/seller_workspace/scripts/maintenance/init_ebay_listing_schema.py"
            ) from exc
        raise
    stored = get_product_source(reuse_id or product_draft_id, database=database)
    if stored is None:
        raise ListingContractError(
            f"unable to reload product draft {reuse_id or product_draft_id}"
        )
    return stored


def _existing_shop_product_draft_id(
    conn: sqlite3.Connection,
    shop_id: int,
    product: CanonicalProduct,
    marketplace_id: str | None = None,
) -> int | None:
    """Return the shop's existing draft for this source identity, if any."""

    selected = str(marketplace_id or "").strip().upper()
    has_listing_lineage = _table_exists(conn, "ebayListingDraftSources") and _table_exists(
        conn, "ebayListingDrafts"
    )
    order_sql = "p.id ASC"
    params: tuple[object, ...] = (shop_id,)
    if has_listing_lineage:
        order_sql = """CASE
            WHEN ? <> '' AND EXISTS (
                SELECT 1
                FROM ebayListingDraftSources preferredLink
                JOIN ebayListingDrafts preferredDraft
                  ON preferredDraft.id = preferredLink.listingDraftId
                WHERE preferredLink.productDraftId = p.id
                  AND preferredDraft.shopId = ?
                  AND preferredDraft.marketplaceId = ?
            ) THEN 0
            WHEN NOT EXISTS (
                SELECT 1 FROM ebayListingDraftSources anyLink
                WHERE anyLink.productDraftId = p.id
            ) THEN 1
            ELSE 2
        END, p.id ASC"""
        params = (shop_id, selected, shop_id, selected)
    try:
        rows = conn.execute(
            f"""
            SELECT p.id, c.sourceType, c.sourceId, c.sourceUrl
            FROM ebayProductDrafts p
            JOIN ebaySourceCaptures c ON c.id = p.sourceCaptureId
            JOIN ebayProductDraftOwners o ON o.productDraftId = p.id
            WHERE o.shopId = ?
            ORDER BY {order_sql}
            """,
            params,
        ).fetchall()
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc).lower():
            raise ListingContractError(
                "eBay source schema is missing; run projects/seller_workspace/scripts/maintenance/init_ebay_listing_schema.py"
            ) from exc
        raise
    canonical_url = strip_url_query_and_fragment(product.source_url)
    for row in rows:
        draft_id = int(row[0])
        if str(row[1]) == product.source_type and str(row[2]) == product.source_id:
            return draft_id
        stored_url = strip_url_query_and_fragment(row[3] if row[3] is not None else "")
        if canonical_url and stored_url == canonical_url:
            return draft_id
    return None


def find_shop_product_draft_id(
    shop_id: int,
    product: CanonicalProduct,
    *,
    marketplace_id: str | None = None,
    database: str | Path = DATABASE,
) -> int | None:
    """Return this shop's existing product draft for the source, if any."""

    source_url = strip_url_query_and_fragment(product.source_url) or None
    if source_url != product.source_url:
        product = replace(product, source_url=source_url)
    with connect_database(database) as conn:
        return _existing_shop_product_draft_id(
            conn, shop_id, product, marketplace_id=marketplace_id
        )


def list_shop_known_source_occupancy(
    shop_id: int,
    *,
    database: str | Path = DATABASE,
) -> dict[str, tuple[str, ...]]:
    """Return overlay keys already listed or in Review, grouped by marketplace."""

    if shop_id <= 0:
        raise ListingContractError("shop_id must be greater than zero")
    with connect_database(database) as conn:
        occupancy = _occupied_source_occupancy(conn, shop_id)
    return {marketplace: tuple(keys) for marketplace, keys in occupancy.items()}


def list_linked_shops_known_source_occupancy(
    shop_id: int,
    *,
    database: str | Path = DATABASE,
) -> dict[str, tuple[str, ...]]:
    """Return occupancy across shops owned by the same web account.

    Extension credentials identify one shop rather than a web session.  The
    ``webUserShops`` ownership relation is therefore used to find sibling
    shops.  Legacy installations without that relation safely fall back to
    the authenticated shop only.
    """

    if shop_id <= 0:
        raise ListingContractError("shop_id must be greater than zero")
    with connect_database(database) as conn:
        linked_shop_ids = [int(shop_id)]
        if _table_exists(conn, "webUserShops"):
            linked_shop_ids = [
                int(row[0])
                for row in conn.execute(
                    """SELECT DISTINCT sibling.shopId
                       FROM webUserShops owner
                       JOIN webUserShops sibling ON sibling.userId=owner.userId
                       WHERE owner.shopId=?
                       ORDER BY sibling.shopId""",
                    (int(shop_id),),
                ).fetchall()
            ] or [int(shop_id)]
        combined: dict[str, list[str]] = {}
        for linked_shop_id in linked_shop_ids:
            for marketplace, keys in _occupied_source_occupancy(conn, linked_shop_id).items():
                _add_occupancy(combined, marketplace, tuple(keys))
    return {marketplace: tuple(keys) for marketplace, keys in combined.items()}


def list_shop_known_source_keys(
    shop_id: int,
    marketplace_id: str | None = None,
    *,
    database: str | Path = DATABASE,
) -> tuple[str, ...]:
    """Return overlay keys for sources already listed or in Review for this shop."""

    occupancy = list_shop_known_source_occupancy(shop_id, database=database)
    selected = str(marketplace_id or "").strip().upper()
    if selected:
        return occupancy.get(selected, ())
    keys: list[str] = []
    for marketplace_keys in occupancy.values():
        keys.extend(marketplace_keys)
    return tuple(dict.fromkeys(keys))


def _table_exists(conn, name: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=? LIMIT 1",
            (name,),
        ).fetchone()
        is not None
    )


def _normalized_occupancy_marketplace(marketplace_id: object, source_url: object = None) -> str:
    marketplace = str(marketplace_id or "").strip().upper()
    if marketplace in SUPPORTED_MARKETPLACES:
        return marketplace
    inferred = infer_marketplace_from_url(str(source_url or ""))
    return inferred if inferred in SUPPORTED_MARKETPLACES else ""


def _add_occupancy(occupancy: dict[str, list[str]], marketplace_id: str, keys: tuple[str, ...]) -> None:
    if not marketplace_id:
        return
    bucket = occupancy.setdefault(marketplace_id, [])
    for key in keys:
        if key and key not in bucket:
            bucket.append(key)


def _occupied_source_occupancy(conn, shop_id: int) -> dict[str, list[str]]:
    """Keys for eBay listings and Review drafts only — not catalog or incomplete captures."""

    occupancy: dict[str, list[str]] = {}
    try:
        has_workflows = _table_exists(conn, "ebayAssistedPublicationWorkflows")
        has_discovered = _table_exists(conn, "ebayDiscoveredListings")
        has_listings = _table_exists(conn, "listings")
        workflow_join = (
            "LEFT JOIN ebayAssistedPublicationWorkflows workflow "
            "ON workflow.listingDraftId=draft.id"
            if has_workflows else ""
        )
        occupancy_clauses = ["draft.status <> 'REJECTED'"]
        if has_workflows:
            live_checks = [
                "workflow.listingDraftId IS NULL",
                "workflow.status <> 'COMPLETED'",
            ]
            if has_discovered:
                live_checks.append(
                    "EXISTS (SELECT 1 FROM ebayDiscoveredListings active "
                    "WHERE active.shopId=draft.shopId "
                    "AND active.ebayId=CAST(workflow.listingId AS TEXT) "
                    "AND active.remoteState='active')"
                )
            if has_listings:
                live_checks.append(
                    "EXISTS (SELECT 1 FROM listings activeListing "
                    "WHERE activeListing.shopId=draft.shopId "
                    "AND CAST(activeListing.ebayId AS TEXT)=CAST(workflow.listingId AS TEXT))"
                )
            occupancy_clauses.append("(" + " OR ".join(live_checks) + ")")
        rows = conn.execute(
            f"""
            SELECT c.sourceType, c.sourceId, c.sourceUrl, draft.marketplaceId
            FROM ebayListingDraftSources link
            JOIN ebayListingDrafts draft ON draft.id = link.listingDraftId
            JOIN ebayProductDrafts product ON product.id = link.productDraftId
            JOIN ebaySourceCaptures c ON c.id = product.sourceCaptureId
            {workflow_join}
            WHERE draft.shopId = ? AND {' AND '.join(occupancy_clauses)}
            """,
            (shop_id,),
        ).fetchall()
        for source_type, source_id, source_url, marketplace_id in rows:
            marketplace = _normalized_occupancy_marketplace(marketplace_id, source_url)
            _add_occupancy(
                occupancy,
                marketplace,
                known_source_keys(
                    source_type=source_type, source_id=source_id, source_url=source_url
                ),
            )
    except sqlite3.OperationalError as exc:
        if "no such table" not in str(exc).lower():
            raise
    try:
        for source_id, marketplace_id in conn.execute(
            """SELECT sourceId, marketplaceId FROM ebayListingDrafts draft
               WHERE shopId = ? AND status <> 'REJECTED'
                 AND NOT EXISTS (
                     SELECT 1 FROM ebayListingDraftSources link
                     WHERE link.listingDraftId=draft.id
                 )""",
            (shop_id,),
        ):
            ident = str(source_id or "").strip()
            if not ident:
                continue
            marketplace = _normalized_occupancy_marketplace(marketplace_id)
            _add_occupancy(occupancy, marketplace, known_source_keys(source_type="vevor", source_id=ident))
            _add_occupancy(occupancy, marketplace, known_source_keys(source_type="amazon", source_id=ident))
    except sqlite3.OperationalError as exc:
        if "no such table" not in str(exc).lower():
            raise
    try:
        has_routes = _table_exists(conn, "ebayListingRoutes")
        has_discovered = _table_exists(conn, "ebayDiscoveredListings")
        route_join = (
            "LEFT JOIN ebayListingRoutes route ON route.shopId = listing.shopId "
            "AND route.ebayId = CAST(listing.ebayId AS TEXT)"
            if has_routes
            else ""
        )
        discovered_join = (
            "LEFT JOIN ebayDiscoveredListings discovered ON discovered.shopId = listing.shopId "
            "AND CAST(discovered.ebayId AS TEXT) = CAST(listing.ebayId AS TEXT)"
            if has_discovered
            else ""
        )
        if has_routes and has_discovered:
            marketplace_expr = "COALESCE(route.marketplaceId, discovered.marketplaceId)"
        elif has_routes:
            marketplace_expr = "route.marketplaceId"
        elif has_discovered:
            marketplace_expr = "discovered.marketplaceId"
        else:
            marketplace_expr = "NULL"
        rows = conn.execute(
            f"""
            SELECT product.url, {marketplace_expr}
            FROM listings listing
            JOIN products product ON product.id = listing.productId
            {route_join}
            {discovered_join}
            WHERE listing.shopId = ?
            """,
            (shop_id,),
        ).fetchall()
        for url, marketplace_id in rows:
            marketplace = _normalized_occupancy_marketplace(marketplace_id, url)
            _add_occupancy(occupancy, marketplace, known_source_keys(source_url=url))
    except sqlite3.OperationalError as exc:
        if "no such table" not in str(exc).lower():
            raise
    return occupancy


def _occupied_source_keys(
    conn, shop_id: int, marketplace_id: str | None = None
) -> list[str]:
    occupancy = _occupied_source_occupancy(conn, shop_id)
    selected = str(marketplace_id or "").strip().upper()
    if selected:
        return list(occupancy.get(selected, ()))
    keys: list[str] = []
    for marketplace_keys in occupancy.values():
        keys.extend(marketplace_keys)
    return keys


def get_product_source(
    product_draft_id: int,
    *,
    database: str | Path = DATABASE,
) -> StoredProductSource | None:
    """Return one canonical product draft together with its immutable evidence."""

    with connect_database(database) as conn:
        row = conn.execute(
            """
            SELECT c.id, p.id, c.sourceType, c.sourceId, c.sourceUrl,
                   c.rawPayloadJson, p.canonicalPayloadJson, p.status,
                   c.capturedAt, p.created
            FROM ebayProductDrafts p
            JOIN ebaySourceCaptures c ON c.id = p.sourceCaptureId
            WHERE p.id = ?
            """,
            (product_draft_id,),
        ).fetchone()
    if not row:
        return None
    return StoredProductSource(
        capture_id=int(row[0]),
        product_draft_id=int(row[1]),
        source_type=str(row[2]),
        source_id=str(row[3]),
        source_url=str(row[4]) if row[4] is not None else None,
        raw_payload=_decode_object(row[5], "rawPayloadJson"),
        canonical_payload=_decode_object(row[6], "canonicalPayloadJson"),
        status=str(row[7]),
        captured_at=int(row[8]),
        created=int(row[9]),
    )


def assign_product_draft_owner(
    product_draft_id: int,
    shop_id: int,
    *,
    database: str | Path = DATABASE,
) -> None:
    """Bind a browser-captured product draft to its authenticated shop."""

    if product_draft_id <= 0 or shop_id <= 0:
        raise ListingContractError("product_draft_id and shop_id must be greater than zero")
    try:
        with connect_database(database) as conn:
            conn.execute(
                "INSERT INTO ebayProductDraftOwners (productDraftId, shopId) VALUES (?, ?)",
                (product_draft_id, shop_id),
            )
    except sqlite3.IntegrityError as exc:
        raise ListingContractError("product draft ownership already exists or is invalid") from exc
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc).lower():
            raise ListingContractError(
                "eBay listing schema is outdated; run projects/seller_workspace/scripts/maintenance/init_ebay_listing_schema.py"
            ) from exc
        raise


def product_draft_belongs_to_shop(
    product_draft_id: int,
    shop_id: int,
    *,
    database: str | Path = DATABASE,
) -> bool:
    """Return whether the authenticated shop owns this browser capture."""

    try:
        with connect_database(database) as conn:
            row = conn.execute(
                "SELECT 1 FROM ebayProductDraftOwners WHERE productDraftId = ? AND shopId = ?",
                (product_draft_id, shop_id),
            ).fetchone()
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc).lower():
            raise ListingContractError(
                "eBay listing schema is outdated; run projects/seller_workspace/scripts/maintenance/init_ebay_listing_schema.py"
            ) from exc
        raise
    return row is not None


def _canonical_description(payload: dict) -> str:
    description = str(payload.get("description") or "")
    supplier_text = payload.get("supplier_text")
    if not isinstance(supplier_text, str) or not supplier_text.strip():
        return description
    if supplier_text.strip() in description:
        return description
    return f"{description}\n\n{supplier_text}".strip() if description else supplier_text.strip()


def canonical_product_from_stored(stored: StoredProductSource) -> CanonicalProduct:
    """Rebuild the typed canonical product from its persisted JSON contract."""

    payload = stored.canonical_payload
    try:
        images = payload["images"]
        videos = payload.get("videos", [])
        facts = payload["facts"]
        if not isinstance(images, list) or any(not isinstance(value, str) for value in images):
            raise TypeError("images")
        if not isinstance(videos, list) or any(not isinstance(value, str) for value in videos):
            raise TypeError("videos")
        if not isinstance(facts, dict):
            raise TypeError("facts")
        return CanonicalProduct(
            source_type=str(payload["source_type"]),
            source_id=str(payload["source_id"]),
            source_url=str(payload["source_url"]) if payload.get("source_url") is not None else None,
            title=str(payload["title"]),
            description=_canonical_description(payload),
            facts=facts,
            images=tuple(images),
            videos=tuple(videos),
        )
    except (KeyError, TypeError) as exc:
        raise ListingContractError("stored canonical product is invalid") from exc


def link_listing_draft_source(
    listing_draft_id: int,
    product_draft_id: int,
    *,
    replace_product: bool = False,
    database: str | Path = DATABASE,
) -> None:
    """Create the mandatory lineage between a listing draft and its product."""

    try:
        with connect_database(database) as conn:
            conn.execute(
                "INSERT INTO ebayListingDraftSources (listingDraftId, productDraftId) VALUES (?, ?)",
                (listing_draft_id, product_draft_id),
            )
    except sqlite3.IntegrityError as exc:
        raise ListingContractError("listing/product draft lineage already exists or is invalid") from exc


def record_llm_run(
    product_draft_id: int,
    listing_draft_id: int | None,
    metadata: ListingLlmCallMetadata,
    request_hash: str,
    response: dict[str, Any],
    *,
    status: str = "VALIDATED",
    database: str | Path = DATABASE,
) -> StoredLlmRun:
    """Persist an audited structured LLM result without prompts or secrets."""

    if len(request_hash) != 64:
        raise ListingContractError("request_hash must be a SHA-256 hexadecimal digest")
    if metadata.mode not in {"mock", "api"}:
        raise ListingContractError("LLM run mode must be mock or api")
    if status not in {"VALIDATED", "REJECTED"}:
        raise ListingContractError("LLM run status must be VALIDATED or REJECTED")
    try:
        with connect_database(database) as conn:
            cursor = conn.execute(
                """
                INSERT INTO ebayLlmRuns (
                    productDraftId, listingDraftId, step, provider, model, mode,
                    requestHash, responseJson, responseId, inputTokens, outputTokens,
                    status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    product_draft_id,
                    listing_draft_id,
                    metadata.step,
                    metadata.provider,
                    metadata.model,
                    metadata.mode,
                    request_hash,
                    _encode_json(response),
                    metadata.response_id,
                    metadata.input_tokens,
                    metadata.output_tokens,
                    status,
                ),
            )
            if cursor.lastrowid is None:
                raise ListingContractError("SQLite did not return an LLM run ID")
            row = conn.execute(
                """
                SELECT id, productDraftId, listingDraftId, step, provider, model,
                       mode, requestHash, responseJson, responseId, inputTokens,
                       outputTokens, status, created
                FROM ebayLlmRuns WHERE id = ?
                """,
                (int(cursor.lastrowid),),
            ).fetchone()
    except sqlite3.IntegrityError as exc:
        raise ListingContractError("unable to persist the audited LLM run") from exc
    if not row:
        raise ListingContractError("unable to reload LLM run")
    return StoredLlmRun(
        run_id=int(row[0]),
        product_draft_id=int(row[1]),
        listing_draft_id=int(row[2]) if row[2] is not None else None,
        step=str(row[3]),
        provider=str(row[4]),
        model=str(row[5]),
        mode=str(row[6]),
        request_hash=str(row[7]),
        response=_decode_object(row[8], "responseJson"),
        response_id=str(row[9]) if row[9] is not None else None,
        input_tokens=int(row[10]) if row[10] is not None else None,
        output_tokens=int(row[11]) if row[11] is not None else None,
        status=str(row[12]),
        created=int(row[13]),
    )


def get_latest_validated_llm_run(
    product_draft_id: int,
    step: str,
    request_hash: str,
    *,
    database: str | Path = DATABASE,
) -> StoredLlmRun | None:
    """Reuse a validated result only when its complete input hash is identical."""

    with connect_database(database) as conn:
        row = conn.execute(
            """
            SELECT id, productDraftId, listingDraftId, step, provider, model,
                   mode, requestHash, responseJson, responseId, inputTokens,
                   outputTokens, status, created
            FROM ebayLlmRuns
            WHERE productDraftId = ? AND step = ? AND requestHash = ?
              AND status = 'VALIDATED'
            ORDER BY id DESC LIMIT 1
            """,
            (product_draft_id, step, request_hash),
        ).fetchone()
    if not row or is_compacted_payload(row[8]):
        return None
    return StoredLlmRun(
        run_id=int(row[0]),
        product_draft_id=int(row[1]),
        listing_draft_id=int(row[2]) if row[2] is not None else None,
        step=str(row[3]),
        provider=str(row[4]),
        model=str(row[5]),
        mode=str(row[6]),
        request_hash=str(row[7]),
        response=_decode_object(row[8], "responseJson"),
        response_id=str(row[9]) if row[9] is not None else None,
        input_tokens=int(row[10]) if row[10] is not None else None,
        output_tokens=int(row[11]) if row[11] is not None else None,
        status=str(row[12]),
        created=int(row[13]),
    )


def create_listing_draft(
    shop_id: int,
    draft: PreparedListingDraft,
    *,
    target_ebay_id: str | None = None,
    database: str | Path = DATABASE,
) -> StoredListingDraft:
    """Persist one generated draft in NEEDS_REVIEW without any eBay API call."""

    if shop_id <= 0:
        raise ListingContractError("shop_id must be greater than zero")
    if draft.status != "NEEDS_REVIEW":
        raise ListingContractError("a new listing draft must have NEEDS_REVIEW status")
    snapshot_json = _encode_json(draft.to_dict())
    normalized_target = str(target_ebay_id or "").strip() or None
    try:
        with connect_database(database) as conn:
            columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(ebayListingDrafts)").fetchall()}
            if "targetEbayId" in columns:
                cursor = conn.execute(
                    """
                    INSERT INTO ebayListingDrafts (
                        shopId, marketplaceId, sourceId, targetEbayId, proposedSnapshotJson,
                        currentSnapshotJson, status
                    ) VALUES (?, ?, ?, ?, ?, ?, 'NEEDS_REVIEW')
                    """,
                    (
                        shop_id,
                        draft.marketplace_id,
                        draft.source_id,
                        normalized_target,
                        snapshot_json,
                        snapshot_json,
                    ),
                )
            else:
                cursor = conn.execute(
                    """
                    INSERT INTO ebayListingDrafts (
                        shopId, marketplaceId, sourceId, proposedSnapshotJson,
                        currentSnapshotJson, status
                    ) VALUES (?, ?, ?, ?, ?, 'NEEDS_REVIEW')
                    """,
                    (
                        shop_id,
                        draft.marketplace_id,
                        draft.source_id,
                        snapshot_json,
                        snapshot_json,
                    ),
                )
            if cursor.lastrowid is None:
                raise ListingContractError("SQLite did not return a listing draft ID")
            draft_id = int(cursor.lastrowid)
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc).lower():
            raise ListingContractError(
                "eBay listing schema is missing; run projects/seller_workspace/scripts/maintenance/init_ebay_listing_schema.py"
            ) from exc
        raise
    stored = get_listing_draft(draft_id, database=database)
    if stored is None:
        raise ListingContractError(f"unable to reload listing draft {draft_id}")
    return stored


def get_listing_draft(
    draft_id: int,
    *,
    database: str | Path = DATABASE,
) -> StoredListingDraft | None:
    """Return a stored draft snapshot and its current review state."""

    with connect_database(database) as conn:
        columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(ebayListingDrafts)").fetchall()}
        if "targetEbayId" in columns:
            row = conn.execute(
                """
                SELECT id, shopId, marketplaceId, sourceId, proposedSnapshotJson,
                       currentSnapshotJson, status, reviewCount, created, updated,
                       targetEbayId
                FROM ebayListingDrafts
                WHERE id = ?
                """,
                (draft_id,),
            ).fetchone()
        else:
            row = conn.execute(
                """
                SELECT id, shopId, marketplaceId, sourceId, proposedSnapshotJson,
                       currentSnapshotJson, status, reviewCount, created, updated
                FROM ebayListingDrafts
                WHERE id = ?
                """,
                (draft_id,),
            ).fetchone()
    return _draft_from_row(row) if row else None


def reopen_validated_listing_draft(
    draft_id: int,
    *,
    database: str | Path = DATABASE,
) -> StoredListingDraft:
    """Reopen a validated draft so the operator can supply Brand/MPN."""

    with connect_database(database) as conn:
        updated = conn.execute(
            """
            UPDATE ebayListingDrafts
            SET status = 'NEEDS_REVIEW', updated = strftime('%s', 'now')
            WHERE id = ? AND status = 'VALIDATED_DRAFT'
            """,
            (draft_id,),
        ).rowcount
    if updated != 1:
        raise ListingContractError(f"listing draft {draft_id} is not a validated draft")
    stored = get_listing_draft(draft_id, database=database)
    if stored is None or stored.status != "NEEDS_REVIEW":
        raise ListingContractError(f"unable to reopen listing draft {draft_id}")
    return stored


def get_listing_draft_product_id(
    draft_id: int,
    *,
    database: str | Path = DATABASE,
) -> int:
    """Return the canonical product linked to one mandatory internal draft."""

    with connect_database(database) as conn:
        row = conn.execute(
            "SELECT productDraftId FROM ebayListingDraftSources WHERE listingDraftId = ?",
            (draft_id,),
        ).fetchone()
    if not row:
        raise ListingContractError(f"listing draft {draft_id} has no canonical product lineage")
    return int(row[0])


def save_listing_draft_current_snapshot(
    draft_id: int,
    snapshot: dict[str, Any],
    *,
    database: str | Path = DATABASE,
) -> StoredListingDraft:
    """Persist operator edits on a draft that is still awaiting publication."""

    encoded = _encode_json(snapshot)
    with connect_database(database) as conn:
        updated = conn.execute(
            """
            UPDATE ebayListingDrafts
            SET currentSnapshotJson = ?, updated = strftime('%s', 'now')
            WHERE id = ? AND status IN ('NEEDS_REVIEW', 'NEEDS_REVALIDATION')
            """,
            (encoded, draft_id),
        ).rowcount
    if updated != 1:
        raise ListingContractError(f"listing draft {draft_id} is not awaiting human review")
    stored = get_listing_draft(draft_id, database=database)
    if stored is None:
        raise ListingContractError(f"unable to reload listing draft {draft_id}")
    return stored


def record_draft_review(
    draft_id: int,
    feedback: DraftReviewFeedback,
    *,
    database: str | Path = DATABASE,
) -> StoredDraftReviewEvent:
    """Atomically append one review event and update the draft review state."""

    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            """
            SELECT currentSnapshotJson, status, reviewCount
            FROM ebayListingDrafts
            WHERE id = ?
            """,
            (draft_id,),
        ).fetchone()
        if not row:
            raise ListingContractError(f"listing draft does not exist: {draft_id}")
        current_snapshot = _decode_object(row[0], "currentSnapshotJson")
        if str(row[1]) not in {"NEEDS_REVIEW", "NEEDS_REVALIDATION"}:
            raise ListingContractError(f"listing draft {draft_id} is not awaiting human review")
        if feedback.decision != "REJECT" and not _same_review_snapshot(
            current_snapshot, feedback.proposed_snapshot
        ):
            raise ListingContractError("review feedback is stale for the current draft snapshot")
        proposed_snapshot = current_snapshot if feedback.decision == "REJECT" else feedback.proposed_snapshot
        sequence = int(row[2]) + 1
        final_snapshot_json = _encode_json(feedback.final_snapshot) if feedback.final_snapshot is not None else None
        current_snapshot_json = final_snapshot_json or _encode_json(proposed_snapshot)
        changes_json = _encode_json([change.__dict__ for change in feedback.changes])
        cursor = conn.execute(
            """
            INSERT INTO ebayDraftReviewEvents (
                listingDraftId, sequence, reviewer, decision, resultingStatus,
                proposedSnapshotJson, finalSnapshotJson, correctionsJson, comment
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                draft_id,
                sequence,
                feedback.reviewer,
                feedback.decision,
                feedback.resulting_status,
                _encode_json(proposed_snapshot),
                final_snapshot_json,
                changes_json,
                feedback.comment,
            ),
        )
        if cursor.lastrowid is None:
            raise ListingContractError("SQLite did not return a draft review event ID")
        event_id = int(cursor.lastrowid)
        conn.execute(
            """
            UPDATE ebayListingDrafts
            SET currentSnapshotJson = ?, status = ?, reviewCount = ?,
                updated = strftime('%s', 'now')
            WHERE id = ?
            """,
            (current_snapshot_json, feedback.resulting_status, sequence, draft_id),
        )
        event_row = conn.execute(
            """
            SELECT id, listingDraftId, sequence, reviewer, decision,
                   resultingStatus, correctionsJson, comment, created
            FROM ebayDraftReviewEvents
            WHERE id = ?
            """,
            (event_id,),
        ).fetchone()
    if not event_row:
        raise ListingContractError(f"unable to reload draft review event {event_id}")
    return _review_event_from_row(event_row)


def list_draft_review_events(
    draft_id: int,
    *,
    database: str | Path = DATABASE,
) -> tuple[StoredDraftReviewEvent, ...]:
    """Return the immutable review history in sequence order."""

    with connect_database(database) as conn:
        rows = conn.execute(
            """
            SELECT id, listingDraftId, sequence, reviewer, decision,
                   resultingStatus, correctionsJson, comment, created
            FROM ebayDraftReviewEvents
            WHERE listingDraftId = ?
            ORDER BY sequence
            """,
            (draft_id,),
        ).fetchall()
    return tuple(_review_event_from_row(row) for row in rows)


def _draft_from_row(row) -> StoredListingDraft:
    target = None
    if len(row) > 10 and row[10] is not None and str(row[10]).strip():
        target = str(row[10]).strip()
    current_snapshot = _decode_object(row[5], "currentSnapshotJson")
    proposed_snapshot = _decode_object(row[4], "proposedSnapshotJson")
    if is_compacted_payload(proposed_snapshot):
        # The immutable original is represented by its SHA-256 after the
        # publication workflow is fully linked. Runtime consumers operate on
        # the canonical current snapshot, which is never compacted.
        proposed_snapshot = current_snapshot
    return StoredListingDraft(
        draft_id=int(row[0]),
        shop_id=int(row[1]),
        marketplace_id=str(row[2]),
        source_id=str(row[3]),
        proposed_snapshot=proposed_snapshot,
        current_snapshot=current_snapshot,
        status=str(row[6]),
        review_count=int(row[7]),
        created=int(row[8]),
        updated=int(row[9]),
        target_ebay_id=target,
    )


def get_listing_draft_for_product(
    product_draft_id: int,
    shop_id: int,
    *,
    database: str | Path = DATABASE,
) -> StoredListingDraft | None:
    """Return the latest unfinished generation linked to this capture."""
    with connect_database(database) as conn:
        workflow_join = ""
        workflow_filter = ""
        if _table_exists(conn, "ebayAssistedPublicationWorkflows"):
            workflow_join = (
                "LEFT JOIN ebayAssistedPublicationWorkflows workflow "
                "ON workflow.listingDraftId=d.id"
            )
            workflow_filter = "AND COALESCE(workflow.status, '') <> 'COMPLETED'"
        row = conn.execute(
            f"""
            SELECT d.id, d.shopId, d.marketplaceId, d.sourceId, d.proposedSnapshotJson,
                   d.currentSnapshotJson, d.status, d.reviewCount, d.created, d.updated,
                   d.targetEbayId
            FROM ebayListingDraftSources link
            JOIN ebayListingDrafts d ON d.id = link.listingDraftId
            {workflow_join}
            WHERE link.productDraftId = ? AND d.shopId = ?
              AND d.status IN ('NEEDS_REVIEW', 'NEEDS_REVALIDATION', 'VALIDATED_DRAFT')
              {workflow_filter}
            ORDER BY d.updated DESC, d.id DESC
            LIMIT 1
            """,
            (product_draft_id, shop_id),
        ).fetchone()
    return _draft_from_row(row) if row else None


def _review_event_from_row(row) -> StoredDraftReviewEvent:
    changes = _decode_array(row[6], "correctionsJson")
    return StoredDraftReviewEvent(
        event_id=int(row[0]),
        draft_id=int(row[1]),
        sequence=int(row[2]),
        reviewer=str(row[3]),
        decision=str(row[4]),
        resulting_status=str(row[5]),
        changes=tuple(changes),
        comment=str(row[7]) if row[7] is not None else None,
        created=int(row[8]),
    )


def _same_review_snapshot(stored: dict[str, Any], proposed: dict[str, Any]) -> bool:
    """True when both payloads describe the same listing draft after parse round-trip."""

    if stored == proposed:
        return True
    try:
        return parse_prepared_listing_draft(stored).to_dict() == parse_prepared_listing_draft(proposed).to_dict()
    except ListingContractError:
        return False


def _encode_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _decode_object(raw_value: str, field: str) -> dict[str, Any]:
    value = json.loads(raw_value)
    if not isinstance(value, dict):
        raise ListingContractError(f"stored {field} must contain a JSON object")
    return value


def _decode_array(raw_value: str, field: str) -> list[dict[str, Any]]:
    value = json.loads(raw_value)
    if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
        raise ListingContractError(f"stored {field} must contain a JSON object array")
    return value
