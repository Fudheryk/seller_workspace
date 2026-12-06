from __future__ import annotations

import csv
import html
import json
import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
from pathlib import Path
from typing import Callable, Iterable

from projects.seller_workspace.core.database import DATABASE, connect_database
from projects.seller_workspace.services.ebay.listing.ebay_offer_service import public_listing_url
from projects.seller_workspace.services.ebay.listing.models import AspectDefinition
from projects.seller_workspace.services.ebay.source_currency import infer_source_currency

UNAVAILABLE_PRICE = Decimal("9.99")
CSV_DELIMITER = ";"
MULTI_VALUE_SEPARATOR = " | "
COUNTRY_ORIGIN_NAMES = frozenset({"pays d'origine", "ursprungsland", "country of origin"})


class _TextExtractor(HTMLParser):
    BLOCKS = frozenset({
        "address", "article", "aside", "blockquote", "br", "div", "footer", "h1", "h2",
        "h3", "h4", "h5", "h6", "header", "hr", "li", "main", "nav", "ol", "p",
        "pre", "section", "table", "tr", "ul",
    })

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.ignored_depth = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag.casefold() in {"script", "style", "template"}:
            self.ignored_depth += 1
            return
        if self.ignored_depth:
            return
        if tag.casefold() in self.BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag.casefold() in {"script", "style", "template"}:
            self.ignored_depth = max(0, self.ignored_depth - 1)
            return
        if self.ignored_depth:
            return
        if tag.casefold() in self.BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.ignored_depth:
            self.parts.append(data)


def html_to_audit_text(value: object) -> str:
    parser = _TextExtractor()
    parser.feed(str(value or ""))
    parser.close()
    text = html.unescape("".join(parser.parts)).replace("\xa0", " ")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


@dataclass(frozen=True)
class ListingBase:
    ebay_id: str
    marketplace_id: str
    db_title: str
    db_category_id: str
    db_category_name: str
    sku: str
    remote_state: str
    sale_price: str
    sale_currency: str
    purchase_price: str
    purchase_currency: str
    source_url: str


@dataclass(frozen=True)
class ListingContent:
    title: str
    category_id: str
    category_name: str
    description_text: str
    aspects: tuple[tuple[str, str], ...]
    source: str = "EBAY_LIVE"
    error: str = ""


@dataclass(frozen=True)
class CategoryExport:
    marketplace_id: str
    category_id: str
    category_name: str
    filename: str
    allowed_values_filename: str
    listing_count: int
    required_aspects: int
    optional_aspects: int
    incomplete_rows: int


def load_shop_listings(
    shop_id: int,
    *,
    include_ended: bool = False,
    database: str | Path = DATABASE,
) -> list[ListingBase]:
    state_filter = "" if include_ended else "AND discovered.remoteState IN ('active', 'unknown')"
    with connect_database(database) as conn:
        rows = conn.execute(
            f"""
            SELECT discovered.ebayId,
                   discovered.marketplaceId,
                   discovered.title,
                   discovered.categoryId,
                   discovered.categoryName,
                   COALESCE(route.sku, discovered.sku, ''),
                   discovered.remoteState,
                   CASE
                     WHEN sync.lastSyncedAt >= MAX(COALESCE(discovered.lastSeenApiAt, 0),
                                                   COALESCE(discovered.lastSeenCsvAt, 0))
                     THEN sync.price
                     ELSE discovered.currentPrice
                   END,
                   discovered.currency,
                   CASE
                     WHEN product.id IS NULL THEN NULL
                     WHEN CAST(COALESCE(product.price, 0) AS REAL) > 0
                      AND CAST(product.price AS REAL) <> 9.99
                      AND COALESCE(product.online, 0) = 1
                      AND COALESCE(product.quantity, 0) > 0
                     THEN product.price
                     ELSE (
                       SELECT change.value
                         FROM supplierOfferChanges AS change
                        WHERE change.productId = product.id
                          AND change.field = 'supplier_price'
                          AND CAST(change.value AS REAL) > 0
                          AND CAST(change.value AS REAL) <> 9.99
                        ORDER BY change.observedAt DESC
                        LIMIT 1
                     )
                   END,
                   product.url
              FROM ebayDiscoveredListings AS discovered
              LEFT JOIN ebayListingRoutes AS route
                ON route.shopId = discovered.shopId AND route.ebayId = discovered.ebayId
              LEFT JOIN ebayListingSyncState AS sync
                ON sync.shopId = discovered.shopId AND sync.ebayId = discovered.ebayId
              LEFT JOIN listings AS listing
                ON listing.shopId = discovered.shopId
               AND CAST(listing.ebayId AS TEXT) = discovered.ebayId
              LEFT JOIN products AS product ON product.id = listing.productId
             WHERE discovered.shopId = ?
               AND discovered.linkStatus != 'ignored'
               {state_filter}
             ORDER BY discovered.marketplaceId, discovered.categoryId, discovered.ebayId
            """,
            (int(shop_id),),
        ).fetchall()
    result = []
    for row in rows:
        purchase_price = _valid_purchase_price(row[9])
        source_url = str(row[10] or "").strip()
        result.append(ListingBase(
            ebay_id=str(row[0]), marketplace_id=str(row[1] or ""),
            db_title=str(row[2] or ""), db_category_id=str(row[3] or ""),
            db_category_name=str(row[4] or ""), sku=str(row[5] or ""),
            remote_state=str(row[6] or ""), sale_price=str(row[7] or ""),
            sale_currency=str(row[8] or ""), purchase_price=purchase_price,
            purchase_currency=(infer_source_currency(source_url, str(row[8] or "")) if source_url else ""),
            source_url=source_url,
        ))
    return result


def export_shop_listing_audit(
    shop_id: int,
    output_dir: str | Path,
    *,
    content_loader: Callable[[ListingBase], ListingContent],
    taxonomy_loader: Callable[[str, str], tuple[AspectDefinition, ...]],
    include_ended: bool = False,
    database: str | Path = DATABASE,
    progress: Callable[[int, int, ListingBase], None] | None = None,
) -> list[CategoryExport]:
    listings = load_shop_listings(shop_id, include_ended=include_ended, database=database)
    target = Path(output_dir)
    target.mkdir(parents=True, exist_ok=True)
    grouped: dict[tuple[str, str], list[tuple[ListingBase, ListingContent]]] = {}
    total = len(listings)
    for index, listing in enumerate(listings, start=1):
        if progress:
            progress(index, total, listing)
        try:
            content = content_loader(listing)
        except Exception as exc:  # an audit must continue and expose individual API failures
            content = ListingContent(
                title=listing.db_title,
                category_id=listing.db_category_id,
                category_name=listing.db_category_name,
                description_text="",
                aspects=(),
                source="DB_PARTIAL_FALLBACK",
                error=f"{type(exc).__name__}: {exc}",
            )
        category_id = content.category_id or listing.db_category_id or "UNKNOWN"
        grouped.setdefault((listing.marketplace_id, category_id), []).append((listing, content))

    exports = []
    for (marketplace_id, category_id), entries in sorted(grouped.items()):
        category_name = next((item.category_name for _, item in entries if item.category_name), "")
        taxonomy_error = ""
        try:
            definitions = taxonomy_loader(marketplace_id, category_id) if category_id != "UNKNOWN" else ()
        except Exception as exc:
            definitions = ()
            taxonomy_error = f"{type(exc).__name__}: {exc}"
        definitions = tuple(sorted(definitions, key=lambda item: (not item.required, item.name.casefold())))
        known = {definition.name.casefold() for definition in definitions}
        observed_names = sorted({
            name for _, content in entries for name, _ in content.aspects
            if name.casefold() not in known
        }, key=str.casefold)
        filename = _category_filename(marketplace_id, category_id, category_name)
        allowed_values_filename = filename.removesuffix(".csv") + "__valeurs-autorisees.csv"
        with (target / filename).open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(
                handle,
                fieldnames=_base_headers() + [_aspect_header(item) for item in definitions]
                + [_unknown_aspect_header(name) for name in observed_names],
                delimiter=CSV_DELIMITER,
                extrasaction="ignore",
            )
            writer.writeheader()
            for listing, content in entries:
                values = _aspect_values(content.aspects)
                row = _base_row(
                    shop_id, listing, content, taxonomy_error,
                    definitions=definitions, aspect_values=values,
                )
                for definition in definitions:
                    row[_aspect_header(definition)] = values.get(definition.name.casefold(), "")
                for name in observed_names:
                    row[_unknown_aspect_header(name)] = values.get(name.casefold(), "")
                writer.writerow(row)
        _write_allowed_values(
            target / allowed_values_filename,
            marketplace_id,
            category_id,
            category_name,
            definitions,
            shared_directory=target,
        )
        exports.append(CategoryExport(
            marketplace_id=marketplace_id, category_id=category_id,
            category_name=category_name, filename=filename,
            allowed_values_filename=allowed_values_filename, listing_count=len(entries),
            required_aspects=sum(item.required for item in definitions),
            optional_aspects=sum(not item.required for item in definitions) + len(observed_names),
            incomplete_rows=sum(bool(content.error) for _, content in entries),
        ))
    _write_manifest(target, shop_id, exports)
    return exports


def _valid_purchase_price(value: object) -> str:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return ""
    return "" if amount <= 0 or amount == UNAVAILABLE_PRICE else format(amount, "f")


def _aspect_values(aspects: Iterable[tuple[str, str]]) -> dict[str, str]:
    values: dict[str, list[str]] = {}
    for name, value in aspects:
        normalized_name = str(name or "").strip().casefold()
        normalized_value = str(value or "").strip()
        if normalized_name and normalized_value and normalized_value not in values.setdefault(normalized_name, []):
            values[normalized_name].append(normalized_value)
    return {name: MULTI_VALUE_SEPARATOR.join(items) for name, items in values.items()}


def _aspect_header(definition: AspectDefinition) -> str:
    status = "OBLIGATOIRE" if definition.required else "OPTIONNEL"
    return (
        f"{status} — {definition.name} [type={definition.data_type}; mode={definition.mode}; "
        f"cardinalité={definition.cardinality}; max={definition.max_length}]"
    )


def _unknown_aspect_header(name: str) -> str:
    return f"OBSERVÉ HORS TAXONOMIE — {name} [type inconnu]"


def _base_headers() -> list[str]:
    return [
        "statut_audit", "erreur_audit", "source_contenu", "shop_interne_id", "marketplace",
        "ebay_listing_id", "sku", "etat_ebay", "titre", "longueur_titre", "categorie_id",
        "categorie_nom", "description_sans_html", "longueur_description",
        "champs_obligatoires_manquants", "nombre_champs_obligatoires_manquants",
        "champs_optionnels_renseignes", "nombre_champs_optionnels_total",
        "couverture_champs_optionnels_pct", "prix_achat", "devise_achat", "prix_vente",
        "devise_vente", "lien_fournisseur", "lien_ebay",
    ]


def _base_row(
    shop_id: int,
    listing: ListingBase,
    content: ListingContent,
    taxonomy_error: str,
    *,
    definitions: tuple[AspectDefinition, ...],
    aspect_values: dict[str, str],
) -> dict[str, object]:
    error = " ; ".join(item for item in (content.error, taxonomy_error) if item)
    title = content.title or listing.db_title
    description = html_to_audit_text(content.description_text)
    missing_required = [
        item.name for item in definitions
        if item.required and not aspect_values.get(item.name.casefold(), "").strip()
    ]
    optional = [item for item in definitions if not item.required]
    optional_filled = sum(
        bool(aspect_values.get(item.name.casefold(), "").strip()) for item in optional
    )
    status = "INCOMPLET" if error else ("A_REVOIR" if missing_required else "COMPLET")
    return {
        "statut_audit": status,
        "erreur_audit": error,
        "source_contenu": content.source,
        "shop_interne_id": shop_id,
        "marketplace": listing.marketplace_id,
        "ebay_listing_id": listing.ebay_id,
        "sku": listing.sku,
        "etat_ebay": listing.remote_state,
        "titre": title,
        "longueur_titre": len(title),
        "categorie_id": content.category_id or listing.db_category_id,
        "categorie_nom": content.category_name or listing.db_category_name,
        "description_sans_html": description,
        "longueur_description": len(description),
        "champs_obligatoires_manquants": MULTI_VALUE_SEPARATOR.join(missing_required),
        "nombre_champs_obligatoires_manquants": len(missing_required),
        "champs_optionnels_renseignes": optional_filled,
        "nombre_champs_optionnels_total": len(optional),
        "couverture_champs_optionnels_pct": (
            f"{optional_filled * 100 / len(optional):.1f}" if optional else ""
        ),
        "prix_achat": listing.purchase_price,
        "devise_achat": listing.purchase_currency,
        "prix_vente": listing.sale_price,
        "devise_vente": listing.sale_currency,
        "lien_fournisseur": listing.source_url,
        "lien_ebay": public_listing_url(listing.marketplace_id, listing.ebay_id),
    }


def _category_filename(marketplace_id: str, category_id: str, category_name: str) -> str:
    leaf = category_name.split(":")[-1].strip() if category_name else "categorie-inconnue"
    normalized = unicodedata.normalize("NFKD", leaf).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", normalized).strip("-").lower()[:70]
    return f"{marketplace_id}__{category_id}__{slug or 'categorie'}.csv"


def _write_manifest(target: Path, shop_id: int, exports: list[CategoryExport]) -> None:
    with (target / "manifest.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle, delimiter=CSV_DELIMITER)
        writer.writerow([
            "shop_interne_id", "marketplace", "categorie_id", "categorie_nom", "fichier",
            "annexe_valeurs_autorisees",
            "annonces", "champs_obligatoires", "champs_optionnels", "lignes_incompletes",
        ])
        for item in exports:
            writer.writerow([
                shop_id, item.marketplace_id, item.category_id, item.category_name, item.filename,
                item.allowed_values_filename,
                item.listing_count, item.required_aspects, item.optional_aspects, item.incomplete_rows,
            ])


def _write_allowed_values(
    path: Path,
    marketplace_id: str,
    category_id: str,
    category_name: str,
    definitions: tuple[AspectDefinition, ...],
    *,
    shared_directory: Path,
) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle, delimiter=CSV_DELIMITER)
        writer.writerow([
            "marketplace", "categorie_id", "categorie_nom", "champ", "statut", "type_donnee",
            "mode_saisie", "cardinalite", "longueur_maximale", "utilisable_variations",
            "nombre_valeurs_autorisees", "fichier_valeurs_autorisees",
            "index_valeur_autorisee", "valeur_autorisee",
        ])
        for definition in definitions:
            shared_filename = ""
            if _is_country_origin(definition) and definition.allowed_values:
                shared_filename = _write_shared_country_values(
                    shared_directory, marketplace_id, definition.name, definition.allowed_values
                )
            allowed_values: tuple[str | None, ...] = (
                (None,) if shared_filename else (definition.allowed_values or (None,))
            )
            for index, value in enumerate(allowed_values, start=1):
                writer.writerow([
                    marketplace_id,
                    category_id,
                    category_name,
                    definition.name,
                    "OBLIGATOIRE" if definition.required else "OPTIONNEL",
                    definition.data_type,
                    definition.mode,
                    definition.cardinality,
                    definition.max_length,
                    "OUI" if definition.variation_specific else "NON",
                    len(definition.allowed_values),
                    shared_filename,
                    index if value is not None else "",
                    value or "",
                ])


def _is_country_origin(definition: AspectDefinition) -> bool:
    return definition.name.strip().casefold() in COUNTRY_ORIGIN_NAMES


def _write_shared_country_values(
    target: Path,
    marketplace_id: str,
    aspect_name: str,
    values: tuple[str, ...],
) -> str:
    filename = f"{marketplace_id}__pays-origine__valeurs-autorisees.csv"
    with (target / filename).open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle, delimiter=CSV_DELIMITER)
        writer.writerow(["marketplace", "champ", "index", "valeur_autorisee"])
        for index, value in enumerate(sorted(set(values), key=str.casefold), start=1):
            writer.writerow([marketplace_id, aspect_name, index, value])
    return filename
