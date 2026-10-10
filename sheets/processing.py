import re
import time

from projects.seller_workspace.core.logging import LogLevel, console
from projects.seller_workspace.core.url_utils import clean_url


def _dependencies():
    import projects.seller_workspace.sheets.product_repository as SP
    import projects.seller_workspace.sheets.reference_repository as SR
    import projects.seller_workspace.sheets.shop_product_database as SPD
    from projects.seller_workspace.shop.repository import get_shop_catalog

    return {
        "get_shop_listing_database": SPD.get_shop_listing_database,
        "get_products": SP.get_products,
        "get_shop_quantities_database": SPD.get_shop_quantities_database,
        "get_shop_products_database": SPD.get_shop_products_database,
        "get_tracked_platform_domains": SR.get_tracked_platform_domains,
        "get_product_id_by_reference": SR.get_product_id_by_reference,
        "get_shop_catalog": get_shop_catalog,
        "time": time.time,
        "clean_url": clean_url,
    }


def product_domain(clean_url):
    raw_domain = re.sub(r"^https?://(www\.)?", "", clean_url).split("/")[0]
    if raw_domain.startswith("w3line.pro"):
        return "w3line.pro"
    if raw_domain.startswith("michevre.chickenkiller.com"):
        return "w3line.pro"
    return raw_domain


def process_shop_listing(shop_id, listing_sheet, dependencies=None):
    deps = _dependencies() if dependencies is None else dependencies
    console(LogLevel.INFO, f"Traitement des données du listing du shop {shop_id}", False)
    listing_database = deps["get_shop_listing_database"](shop_id)
    update_listings = []
    insert_listings = []
    delete_listings = set(listing_database)
    console(LogLevel.INFO, "Listing à vérifier", False)
    console(LogLevel.INFO, delete_listings, False)
    console(LogLevel.INFO, "Lecture du listing saisi", False)
    products = deps["get_products"](shop_id)
    quantities = deps["get_shop_quantities_database"](shop_id)

    for listing in listing_sheet["listing_data"]:
        console(LogLevel.INFO, "\n####### LISTING #######\n", False)
        try:
            reference = listing["reference"]
            ebay_id = listing["ebay_id"]
            margin = listing["margin"]
            quantity = listing["quantity"]
            stock_pending = 1 if listing.get("stock_pending") and int(listing["stock_pending"]) > 0 else 0
            product_id = products.get(reference)
            quantity_id = quantities.get(quantity)
            console(
                LogLevel.INFO,
                f"Vérification des informations : product_id={product_id}, reference={reference}, ebay_id={ebay_id}, margin={margin}, quantity_id={quantity_id}, stock_pending={stock_pending}",
                False,
            )
            if product_id and ebay_id and margin and quantity_id is not None:
                console(LogLevel.INFO, "Informations complètes et valides", False)
                if reference in listing_database:
                    console(LogLevel.INFO, "Listing déjà enregistré, mise à jour en file d'attente", False)
                    update_listings.append(
                        (int(ebay_id), float(margin), int(quantity_id), stock_pending, int(product_id), int(shop_id))
                    )
                    delete_listings.discard(reference)
                else:
                    console(LogLevel.INFO, "Listing non enregistré, insertion en file d'attente", False)
                    insert_listings.append(
                        (int(shop_id), int(product_id), int(ebay_id), float(margin), int(quantity_id))
                    )
            else:
                console(
                    LogLevel.INFO,
                    f"Info manquante : product_id={product_id}, reference={reference}, ebay_id={ebay_id}, margin={margin}, quantity_id={quantity_id}",
                    False,
                )
        except Exception as e:
            console(LogLevel.ERROR, f"Une erreur s'est produite lors de la lecture du listing : {e}")
            console(LogLevel.ERROR, f"Listing en cause : {listing}")
    console(LogLevel.INFO, "Fin de lecture du listing", False)
    return update_listings, insert_listings, delete_listings


def process_shop_products(shop_id, sheet_products, dependencies=None):
    deps = _dependencies() if dependencies is None else dependencies
    console(LogLevel.INFO, "Traitement des données des produits", False)
    headers, data_shop_products = deps["get_shop_products_database"](shop_id)
    references_index = headers.index("Référence")
    shop_products = [row[references_index] for row in data_shop_products]
    insert_catalog_products = []
    new_products = []
    invalid_urls = []
    delete_catalog_products = set(shop_products)
    console(LogLevel.INFO, "Referential catalog", False)
    console(LogLevel.INFO, delete_catalog_products, False)
    current_timestamp = int(deps["time"]())
    products = deps["get_products"]()
    tracked_domains = deps["get_tracked_platform_domains"]()
    catalog_id = deps["get_shop_catalog"](shop_id)

    for url in sheet_products:
        console(LogLevel.INFO, "\n####### PRODUCT #######\n", False)
        console(LogLevel.INFO, url, False)
        clean_url = deps["clean_url"](url)
        console(LogLevel.INFO, f"clean_url: {clean_url}", False)

        domain = product_domain(clean_url)
        console(LogLevel.INFO, f"domain: {domain}", False)
        if domain not in tracked_domains:
            console(LogLevel.INFO, f"INVALID: {domain}", False)
            invalid_urls.append(url)
            continue

        reference = products.get(clean_url)
        if reference:
            console(LogLevel.INFO, f"Produit existant: {reference}", False)
            if reference in shop_products:
                console(LogLevel.INFO, f"Produit {reference} déjà dans catalogue du shop", False)
                delete_catalog_products.discard(reference)
            else:
                console(LogLevel.INFO, f"Produit {reference} non présent dans le catalogue du shop", False)
                product_id = deps["get_product_id_by_reference"](reference)
                insert_catalog_products.append((int(catalog_id), int(product_id), current_timestamp, current_timestamp))
        else:
            console(LogLevel.INFO, f"Nouveau produit découvert : {clean_url}", False)
            new_products.append((clean_url, catalog_id))
    return insert_catalog_products, new_products, delete_catalog_products
