import projects.seller_workspace.core.product_records as product_records
from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.core.logging import LogLevel, console, log_activity
from projects.seller_workspace.core.retry import retry_operation
from projects.seller_workspace.services.ebay.discovered_listings import reconcile_discovered_listing_links
from projects.seller_workspace.services.ebay.listing_association import initialize_confirmed_listing_associations
from projects.seller_workspace.services.ebay.listing_pricing import percent_from_multiplier


class LegacySpreadsheetSourceDisabled(RuntimeError):
    """Raised when retired Google Sheet input attempts to mutate seller data."""


def _reject_legacy_spreadsheet_write() -> None:
    raise LegacySpreadsheetSourceDisabled(
        "Google Sheets is retired as a Seller Workspace data source; "
        "use eBay discovery, the web interface or the browser extension"
    )


def fetch_linked_products(cursor, delete_catalog_products):
    console(LogLevel.INFO, "Vérification des produits toujours liés", False)
    placeholders = ",".join(["?" for _ in range(len(delete_catalog_products))])
    check_products_query = f"""
        SELECT p.reference
        FROM products p
        INNER JOIN catalogProduct cp ON cp.productId = p.id
        WHERE p.reference IN ({placeholders})
    """
    console(LogLevel.INFO, check_products_query, False)
    cursor.execute(check_products_query, list(delete_catalog_products))
    return {row[0] for row in cursor.fetchall()}


def delete_orphaned_products(cursor, products_to_delete):
    console(LogLevel.INFO, "Suppression des produits orphelins", False)
    if products_to_delete:
        console(LogLevel.INFO, f"Produits à supprimer : {products_to_delete}")
        placeholders = ",".join(["?" for _ in range(len(products_to_delete))])
        delete_tracking_query = f"""
            DELETE FROM trackings
            WHERE productId IN (
                SELECT id FROM products WHERE reference IN ({placeholders})
            )
        """
        cursor.execute(delete_tracking_query, list(products_to_delete))

        delete_products_query = f"""
            DELETE FROM products
            WHERE reference IN ({placeholders})
        """
        cursor.execute(delete_products_query, list(products_to_delete))
    else:
        console(LogLevel.INFO, "Aucun produit orphelin à supprimer", False)


def process_clean_up_orphaned_products(cursor, delete_catalog_products):
    console(LogLevel.INFO, "Nettoyage des produits orphelins", False)
    if delete_catalog_products:
        try:
            products_still_linked = fetch_linked_products(cursor, delete_catalog_products)
            if products_still_linked:
                console(LogLevel.INFO, "Produits toujours liés :", products_still_linked)
            else:
                console(LogLevel.INFO, "Aucun catalogue rattaché à ces produits", False)
            products_to_delete = delete_catalog_products - products_still_linked
            delete_orphaned_products(cursor, products_to_delete)
        except Exception as e:
            console(LogLevel.ERROR, f"Erreur lors du nettoyage des produits orphelins : {e}")
    else:
        console(LogLevel.INFO, "Pas de produits à nettoyer", False)


def update_listings(cursor, update_listings):
    console(LogLevel.INFO, "Mise à jour des listings", False)
    if update_listings:
        from projects.seller_workspace.services.ebay.listing_pricing import ensure_listing_pricing_connection

        ensure_listing_pricing_connection(cursor.connection)
        console(LogLevel.INFO, update_listings, False)
        update_query = """
        UPDATE listings
        SET ebayId = ?, margin = ?, quantityId = ?, stockPending = ?,
            pricingMode = 'percent', pricingValue = ?
        WHERE productId = ? AND shopId = ?
          AND COALESCE(pricingManaged, 0) = 0
        """
        cursor.executemany(update_query, [_listing_update_row(row) for row in update_listings])
        return cursor.rowcount
    console(LogLevel.INFO, "Pas de mise à jour à effectuer", False)
    return 0


def insert_listings(cursor, insert_listings):
    console(LogLevel.INFO, "Insertion des nouveaux produits", False)
    if insert_listings:
        console(LogLevel.INFO, insert_listings, False)
        insert_query = """
        INSERT INTO listings (shopId, productId, ebayId, margin, quantityId, pricingMode, pricingValue)
        VALUES (?, ?, ?, ?, ?, 'percent', ?)
        """
        cursor.executemany(insert_query, [_listing_insert_row(row) for row in insert_listings])
        return cursor.rowcount
    console(LogLevel.INFO, "Pas d'insertion à effectuer", False)
    return 0


def delete_listings(cursor, shop_id, delete_listings):
    console(LogLevel.INFO, "Suppression des produits non listés", False)
    if delete_listings:
        console(LogLevel.INFO, delete_listings, False)
        placeholders = ",".join(["?" for _ in range(len(delete_listings))])
        delete_query = f"""
            DELETE FROM listings
            WHERE shopId = ? AND productId IN (
                SELECT id FROM products WHERE reference IN ({placeholders})
            )
            AND NOT EXISTS (
                SELECT 1 FROM ebayConfirmedListingAssociations association
                WHERE association.shopId = listings.shopId
                  AND association.productId = listings.productId
            )
        """
        params = [shop_id] + list(delete_listings)
        cursor.execute(delete_query, params)
        return cursor.rowcount
    console(LogLevel.INFO, "Pas de suppression à effectuer", False)
    return 0


def _sheet_percent_from_margin(margin) -> str:
    try:
        return format(percent_from_multiplier(margin), "f")
    except Exception:
        return "0"


def _listing_update_row(row):
    ebay_id, margin, quantity_id, stock_pending, product_id, shop_id = row
    return (
        ebay_id,
        margin,
        quantity_id,
        stock_pending,
        _sheet_percent_from_margin(margin),
        product_id,
        shop_id,
    )


def _listing_insert_row(row):
    shop_id, product_id, ebay_id, margin, quantity_id = row
    return (
        shop_id,
        product_id,
        ebay_id,
        margin,
        quantity_id,
        _sheet_percent_from_margin(margin),
    )


def preserve_confirmed_listing_associations(cursor, shop_id, updates, inserts):
    """Keep the historical GSheet reader from overwriting UI-confirmed links."""

    cursor.execute(
        "SELECT ebayId, productId FROM ebayConfirmedListingAssociations WHERE shopId=?",
        (int(shop_id),),
    )
    rows = cursor.fetchall()
    confirmed_ids = {str(row[0]) for row in rows}
    confirmed_product_ids = {int(row[1]) for row in rows if row[1] is not None}
    safe_updates = [
        row
        for row in updates
        if str(row[0]) not in confirmed_ids and int(row[4]) not in confirmed_product_ids
    ]
    safe_inserts = [
        row
        for row in inserts
        if str(row[2]) not in confirmed_ids and int(row[1]) not in confirmed_product_ids
    ]
    return safe_updates, safe_inserts


def update_shop_listing_database(shop_id, _update_listings, _insert_listings, _delete_listings):
    _reject_legacy_spreadsheet_write()
    console(LogLevel.INFO, f"Mise à jour en base de données du listing du shop {shop_id}", False)
    rows_updated = 0
    rows_inserted = 0
    rows_deleted = 0
    conn = None
    try:
        initialize_confirmed_listing_associations(DATABASE)
        conn = sqlite3.connect(DATABASE)
        if isinstance(conn, sqlite3.Connection):
            from projects.seller_workspace.services.ebay.listing_pricing import ensure_listing_pricing_connection
            ensure_listing_pricing_connection(conn)
        cursor = conn.cursor()
        _update_listings, _insert_listings = preserve_confirmed_listing_associations(
            cursor, shop_id, _update_listings, _insert_listings
        )
        rows_updated = retry_operation(update_listings, cursor, _update_listings)
        rows_inserted = retry_operation(insert_listings, cursor, _insert_listings)
        rows_deleted = retry_operation(delete_listings, cursor, shop_id, _delete_listings)
        conn.commit()
    except Exception as e:
        console(LogLevel.ERROR, f"Erreur lors de la mise à jour du listing : {e}")
        if conn:
            conn.rollback()
            console(LogLevel.INFO, "Base de données: Roll back du listing effectué.")
        raise
    finally:
        if conn:
            conn.close()
    console(LogLevel.INFO, "Mise à jour du listing terminée", False)
    console(
        LogLevel.INFO,
        f"Total : {rows_updated} lignes mises à jour, {rows_inserted} lignes insérées, {rows_deleted} lignes supprimées",
        False,
    )
    try:
        reconciliation = reconcile_discovered_listing_links(int(shop_id), database=DATABASE)
        console(
            LogLevel.INFO,
            "Réconciliation eBay: "
            f"{reconciliation.linked} liés, {reconciliation.untracked} non suivis, "
            f"{reconciliation.conflicts} conflits",
            False,
        )
    except Exception as exc:
        # The unified Listings view is a projection. A projection failure must
        # never undo or block the historical GSheet/database mapping.
        console(LogLevel.WARN, f"Réconciliation du référentiel eBay impossible : {exc}", False)


def update_shop_products_database(shop_id, insert_catalog_products, new_products, delete_catalog_products):
    _reject_legacy_spreadsheet_write()
    console(LogLevel.INFO, f"Mise à jour en base de données des produits du shop {shop_id}", False)
    conn = None
    try:
        conn = sqlite3.connect(DATABASE)
        cursor = conn.cursor()

        if new_products:
            console(LogLevel.INFO, "Products: Insertions de nouveaux produits", False)
            console(LogLevel.INFO, new_products, False)
            product_records.insert_products(new_products)
        else:
            console(LogLevel.INFO, "Products: Pas de nouveaux produits à insérer", False)

        if insert_catalog_products:
            console(LogLevel.INFO, "Catalogs: Insertions de nouveaux produits", False)
            console(LogLevel.INFO, insert_catalog_products, False)
            product_records.insert_catalog_products(insert_catalog_products, cursor)
        else:
            console(LogLevel.INFO, "Catalogs: Pas de nouveaux produits à insérer", False)

        if delete_catalog_products:
            console(LogLevel.INFO, "Products: Suppression des produits du catalogue personnel", False)
            console(LogLevel.INFO, delete_catalog_products, False)
            try:
                placeholders = ",".join(["?" for _ in range(len(delete_catalog_products))])
                delete_query = f"""
                                DELETE FROM catalogProduct
                                WHERE catalogId = (SELECT c.id FROM catalogs c WHERE c.shopId = ?)
                                AND productId IN (
                                    SELECT p.id 
                                    FROM products p
                                    INNER JOIN catalogProduct cp ON cp.productId = p.id AND cp.catalogId = (SELECT c.id FROM catalogs c WHERE c.shopId = ?)
                                    LEFT JOIN listings l ON cp.productId = l.productId AND l.shopId = ?
                                    WHERE p.reference IN ({placeholders}) AND l.id IS NULL
                                )
                                """
                params = [shop_id, shop_id, shop_id] + list(delete_catalog_products)
                cursor.execute(delete_query, params)
                rows_deleted = cursor.rowcount
                console(LogLevel.INFO, f"{rows_deleted} lignes supprimées dans catalogProduct", False)
                process_clean_up_orphaned_products(cursor, delete_catalog_products)
            except Exception as e:
                console(LogLevel.ERROR, f"Erreur lors de la suppression des produits du catalogue personnel : {e}")
        else:
            console(LogLevel.INFO, "Products: Pas de suppression à effectuer", False)

        conn.commit()
    except Exception as e:
        console(LogLevel.ERROR, f"Erreur lors de la mise à jour des produits : {e}")
        if conn:
            conn.rollback()
            console(LogLevel.INFO, "Base de données: Roll back des produits effectué.")
        raise
    finally:
        if conn:
            conn.close()


def update_shop_parameters_database(shop_id, sheet_listing_data, sheet_sales_data, sheet_sales_parameters):
    console(LogLevel.INFO, f"Mise à jour des paramètres du shop {shop_id}", False)
    try:
        default_quantity = sheet_listing_data["default_quantity"]
        pending_order_max = sheet_listing_data["pending_order_max"]
        shipping_delay = sheet_sales_data["shippingDelay"]
        email = sheet_sales_parameters["email"]

        console(
            LogLevel.INFO,
            f"shopId: {shop_id}, email: {email}, shippingDelay: {shipping_delay}, defaultQuantity: {default_quantity}, maxPendingOrder: {pending_order_max}",
            False,
        )

        with sqlite3.connect(DATABASE) as conn:
            cursor = conn.cursor()
            log_activity(f"[INFO] [update_shop_parameters_database] Mise à jour des paramètres du shop {shop_id}")
            cursor.execute(
                """
                UPDATE shopParameters
                SET email = ?, shippingDelay = ?, defaultQuantity = ?, maxPendingOrder = ?
                WHERE shopId = ?
            """,
                (email, shipping_delay, default_quantity, pending_order_max, shop_id),
            )
            conn.commit()
        console(
            LogLevel.INFO,
            "GSheet default_margin/currency ignored; Settings owns ebayListingShopPricing",
            False,
        )
    except sqlite3.Error as e:
        console(LogLevel.ERROR, f"Database error: {e}")
    except Exception as e:
        console(LogLevel.ERROR, f"Error: {e}")
