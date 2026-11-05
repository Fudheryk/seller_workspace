from projects.seller_workspace.core.database import connect_database
import sqlite3
import time

from projects.seller_workspace.core.logging import LogLevel, console, log_activity
from projects.seller_workspace.core.paths import DATABASE_PATH
from projects.seller_workspace.core.reference_codes import generate_reference as _generate_reference
from projects.seller_workspace.core.reference_codes import get_country_id_from_reference as _get_country_id_from_reference
from projects.seller_workspace.core.reference_codes import get_provider_id_from_reference as _get_provider_id_from_reference
from projects.seller_workspace.core.retry import retry_operation as _retry_operation

DATABASE = str(DATABASE_PATH)
domain_reference_cache = {}
country_cache = {}
provider_cache = {}


def retry_operation(func, *args, retry_attempts=10, retry_delay=2, **kwargs):
    return _retry_operation(
        func,
        *args,
        retry_attempts=retry_attempts,
        retry_delay=retry_delay,
        console_func=console,
        sleep_func=time.sleep,
        **kwargs,
    )


def generate_reference(url, id):
    return _generate_reference(
        url,
        id,
        DATABASE,
        domain_reference_cache,
        retry_operation,
        log_activity,
    )


def get_country_id_from_reference(reference):
    return _get_country_id_from_reference(
        reference,
        DATABASE,
        country_cache,
        retry_operation,
        log_activity,
    )


def get_provider_id_from_reference(reference):
    return _get_provider_id_from_reference(
        reference,
        DATABASE,
        provider_cache,
        retry_operation,
        log_activity,
    )


def insert_products_data(cursor, product_values):
    sql_command = """
        INSERT INTO products (id, reference, url, countryId, providerId, created, updated)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(url) DO UPDATE SET updated = EXCLUDED.updated;
    """
    cursor.executemany(sql_command, product_values)
    return cursor.rowcount


def insert_catalog_products(catalog_products, cursor, console_func=console):
    console_func(LogLevel.INFO, f"Insertion dans catalogProduct {len(catalog_products)} enregistrement(s)")
    console_func(LogLevel.INFO, f"Données à insérer : {catalog_products}")
    try:
        insert_query = """
        INSERT INTO catalogProduct (catalogId, productId, created, updated)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(catalogId, productId) DO UPDATE SET
            updated = excluded.updated;
        """
        cursor.executemany(insert_query, catalog_products)
        num_records_affected = cursor.rowcount
        console_func(LogLevel.INFO, f"{num_records_affected} enregistrements insérés/mis à jour dans catalogProduct.")
    except sqlite3.Error as e:
        console_func(LogLevel.ERROR, f"Une erreur est survenue : {e}")


def insert_products(
    url_catalog_pairs,
    database_path=None,
    domain_reference_cache=None,
    country_cache=None,
    provider_cache=None,
    retry_operation_func=retry_operation,
    log_activity_func=log_activity,
    console_func=console,
):
    database_path = database_path or DATABASE
    domain_reference_cache = (
        domain_reference_cache if domain_reference_cache is not None else globals()["domain_reference_cache"]
    )
    country_cache = country_cache if country_cache is not None else globals()["country_cache"]
    provider_cache = provider_cache if provider_cache is not None else globals()["provider_cache"]

    conn = connect_database(database_path)
    cursor = conn.cursor()
    inserted_ids = []

    try:
        cursor.execute("SELECT MAX(id) FROM products")
        last_id = cursor.fetchone()[0] or 0

        existing_urls = set()
        cursor.execute("SELECT url FROM products")
        for row in cursor.fetchall():
            existing_urls.add(row[0])

        new_url_catalog_pairs = [(url, catalog_id) for url, catalog_id in url_catalog_pairs if url not in existing_urls]

        current_timestamp = int(time.time())
        product_values = []
        catalog_product_values = []

        for url, catalog_id in new_url_catalog_pairs:
            new_id = last_id + 1
            reference = _generate_reference(
                url,
                new_id,
                database_path,
                domain_reference_cache,
                retry_operation_func,
                log_activity_func,
            )
            country_id = _get_country_id_from_reference(
                reference,
                database_path,
                country_cache,
                retry_operation_func,
                log_activity_func,
            )
            provider_id = _get_provider_id_from_reference(
                reference,
                database_path,
                provider_cache,
                retry_operation_func,
                log_activity_func,
            )
            product_values.append(
                (new_id, reference, url, country_id, provider_id, current_timestamp, current_timestamp)
            )
            catalog_product_values.append((catalog_id, new_id, current_timestamp, current_timestamp))
            inserted_ids.append(new_id)
            last_id += 1

        if product_values:
            try:
                console_func(LogLevel.INFO, f"Insertion de {len(product_values)} enregistrement(s) products")
                num_products_inserted = retry_operation_func(insert_products_data, cursor, product_values)
                console_func(LogLevel.INFO, f"{num_products_inserted} enregistrements insérés dans products")
                conn.commit()
            except sqlite3.Error as e:
                console_func(LogLevel.ERROR, f"Une erreur est survenue lors de l'insertion des produits : {e}")
                conn.rollback()

        if catalog_product_values:
            console_func(LogLevel.INFO, f"Insertion des catalog_products: {catalog_product_values}")
            insert_catalog_products(catalog_product_values, cursor, console_func)
            conn.commit()

    except sqlite3.Error as e:
        console_func(LogLevel.ERROR, f"Une erreur est survenue : {e}")
        conn.rollback()
    finally:
        conn.close()

    return inserted_ids
