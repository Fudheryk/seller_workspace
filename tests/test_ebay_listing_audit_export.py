from __future__ import annotations

import csv
import sqlite3

from projects.seller_workspace.services.ebay.listing.models import AspectDefinition
from projects.seller_workspace.services.ebay.listing_audit_export import (
    ListingContent,
    export_shop_listing_audit,
    html_to_audit_text,
)


def _database(path):
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE ebayDiscoveredListings (
          shopId INTEGER, ebayId TEXT, marketplaceId TEXT, title TEXT, categoryId TEXT,
          categoryName TEXT, sku TEXT, remoteState TEXT, currentPrice TEXT, currency TEXT,
          lastSeenApiAt INTEGER, lastSeenCsvAt INTEGER, linkStatus TEXT
        );
        CREATE TABLE ebayListingRoutes (shopId INTEGER, ebayId TEXT, sku TEXT);
        CREATE TABLE ebayListingSyncState (
          shopId INTEGER, ebayId TEXT, price TEXT, lastSyncedAt INTEGER
        );
        CREATE TABLE products (
          id INTEGER, price NUMERIC, online INTEGER, quantity INTEGER, url TEXT
        );
        CREATE TABLE listings (shopId INTEGER, ebayId INTEGER, productId INTEGER);
        CREATE TABLE supplierOfferChanges (
          productId INTEGER, field TEXT, value TEXT, observedAt INTEGER
        );
        INSERT INTO products VALUES (7, 9.99, 0, 0, 'https://www.vevor.fr/p_1');
        INSERT INTO listings VALUES (1, 123, 7);
        INSERT INTO supplierOfferChanges VALUES (7, 'supplier_price', '44.50', 20);
        INSERT INTO supplierOfferChanges VALUES (7, 'supplier_price', '9.99', 30);
        INSERT INTO ebayDiscoveredListings VALUES (
          1, '123', 'EBAY_FR', 'Titre DB', '99', 'Parent:Catégorie', 'SKU-1', 'active',
          '89.00', 'EUR', 10, 0, 'linked'
        );
    """)
    conn.commit()
    conn.close()


def test_html_to_audit_text_removes_markup_and_preserves_blocks():
    assert html_to_audit_text(
        "<style>.hidden{display:none}</style><h1>Produit&nbsp;A</h1>"
        "<p>Ligne <b>utile</b></p><script>alert('non')</script>"
    ) == (
        "Produit A\nLigne utile"
    )


def test_export_writes_category_schema_values_and_real_historical_cost(tmp_path):
    database = tmp_path / "db.sqlite"
    _database(database)
    definition = AspectDefinition(
        "Marque", True, "SELECTION_ONLY", "SINGLE", ("VEVOR",), 65,
        data_type="STRING",
    )

    exports = export_shop_listing_audit(
        1,
        tmp_path / "out",
        database=database,
        content_loader=lambda listing: ListingContent(
            title="Titre live vendeur",
            category_id="99",
            category_name="Parent:Catégorie",
            description_text="<div>Description <strong>live</strong></div>",
            aspects=(("Marque", "VEVOR"), ("Champ ancien", "Valeur")),
        ),
        taxonomy_loader=lambda marketplace, category: (definition,),
    )

    assert len(exports) == 1
    with (tmp_path / "out" / exports[0].filename).open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle, delimiter=";"))
    assert rows[0]["titre"] == "Titre live vendeur"
    assert rows[0]["description_sans_html"] == "Description live"
    assert rows[0]["prix_achat"] == "44.50"
    assert rows[0]["OBLIGATOIRE — Marque [type=STRING; mode=SELECTION_ONLY; cardinalité=SINGLE; max=65]"] == "VEVOR"
    assert rows[0]["OBSERVÉ HORS TAXONOMIE — Champ ancien [type inconnu]"] == "Valeur"
    assert (tmp_path / "out" / "manifest.csv").exists()
    annex = tmp_path / "out" / exports[0].allowed_values_filename
    with annex.open(encoding="utf-8-sig", newline="") as handle:
        schema_rows = list(csv.DictReader(handle, delimiter=";"))
    assert schema_rows[0]["champ"] == "Marque"
    assert schema_rows[0]["valeur_autorisee"] == "VEVOR"
    assert schema_rows[0]["index_valeur_autorisee"] == "1"
    assert schema_rows[0]["nombre_valeurs_autorisees"] == "1"


def test_country_origin_values_are_written_once_in_shared_marketplace_file(tmp_path):
    from projects.seller_workspace.services.ebay.listing_audit_export import _write_allowed_values

    definition = AspectDefinition(
        "Pays d'origine", False, "SELECTION_ONLY", "SINGLE", ("France", "Allemagne"), 65
    )
    annex = tmp_path / "category__valeurs-autorisees.csv"
    _write_allowed_values(
        annex, "EBAY_FR", "10", "Catégorie", (definition,), shared_directory=tmp_path
    )
    with annex.open(encoding="utf-8-sig", newline="") as handle:
        row = next(csv.DictReader(handle, delimiter=";"))
    assert row["valeur_autorisee"] == ""
    assert row["fichier_valeurs_autorisees"] == "EBAY_FR__pays-origine__valeurs-autorisees.csv"
    shared = tmp_path / row["fichier_valeurs_autorisees"]
    with shared.open(encoding="utf-8-sig", newline="") as handle:
        values = list(csv.DictReader(handle, delimiter=";"))
    assert {item["valeur_autorisee"] for item in values} == {"France", "Allemagne"}
