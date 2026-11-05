from projects.seller_workspace.core.database import connect_database
import re
import sqlite3

from projects.seller_workspace.core.url_utils import extract_hostname, split_domain


def fetch_provider_and_country(cursor, root_domain, tld):
    cursor.execute(
        "SELECT letter FROM providers WHERE label LIKE ?",
        (f"%{root_domain}%",),
    )
    provider_data = cursor.fetchone()
    if not provider_data:
        raise ValueError(f"Provider not found for root_domain: {root_domain}")

    provider_letter = provider_data[0]
    cursor.execute(
        """
        SELECT c.letter
        FROM countries c
        JOIN country_tlds t ON t.countryId = c.id
        WHERE t.tld = ?
        """,
        (tld,),
    )
    country_data = cursor.fetchone()

    if country_data:
        country_letter = country_data[0]
    else:
        cursor.execute("SELECT letter FROM countries WHERE code = 'com'")
        country_letter = cursor.fetchone()[0]

    return provider_letter, country_letter


def generate_reference(
    url,
    product_id,
    database_path,
    domain_reference_cache,
    retry_operation_func,
    log_activity_func,
):
    hostname = extract_hostname(url)
    if not hostname:
        log_activity_func(f"[ERROR] [generate_reference] Invalid URL: {url}")
        raise ValueError(f"[generate_reference] Invalid URL: {url}")

    subdomain, root_domain, tld = split_domain(hostname)
    if not root_domain or not tld:
        log_activity_func(f"[ERROR] [generate_reference] Invalid domain structure: {hostname}")
        raise ValueError(f"[generate_reference] Invalid domain structure: {hostname}")

    cache_key = f"{root_domain}.{tld}"
    if cache_key in domain_reference_cache:
        provider_letter, country_letter = domain_reference_cache[cache_key]
    else:
        conn = connect_database(database_path)
        cursor = conn.cursor()
        try:
            provider_letter, country_letter = retry_operation_func(
                fetch_provider_and_country,
                cursor,
                root_domain,
                tld,
            )
            domain_reference_cache[cache_key] = (provider_letter, country_letter)
        finally:
            conn.close()

    return f"P{provider_letter}{country_letter}{product_id:06d}"


def fetch_country_id(cursor, country_letter):
    cursor.execute("SELECT id FROM countries WHERE letter = ?", (country_letter,))
    country_data = cursor.fetchone()
    return country_data[0] if country_data else None


def get_country_id_from_reference(
    reference,
    database_path,
    country_cache,
    retry_operation_func,
    log_activity_func,
):
    match = re.match(r"^P[A-Z]([A-Z])\d{6}$", reference)
    if not match:
        log_activity_func(f"[ERROR] [get_country_id_from_reference] Invalid reference format: {reference}")
        raise ValueError(f"[get_country_id_from_reference] Invalid reference format: {reference}")

    country_letter = match.group(1)
    if country_letter in country_cache:
        return country_cache[country_letter]

    conn = connect_database(database_path)
    cursor = conn.cursor()
    try:
        country_id = retry_operation_func(fetch_country_id, cursor, country_letter)
        if country_id is not None:
            country_cache[country_letter] = country_id
            return country_id
        log_activity_func(f"[ERROR] [get_country_id_from_reference] Country ID not found for letter: {country_letter}")
        raise ValueError(f"Country ID not found for letter: {country_letter}")
    finally:
        conn.close()


def fetch_provider_id(cursor, provider_letter):
    cursor.execute("SELECT id FROM providers WHERE letter = ?", (provider_letter,))
    provider_data = cursor.fetchone()
    return provider_data[0] if provider_data else None


def get_provider_id_from_reference(
    reference,
    database_path,
    provider_cache,
    retry_operation_func,
    log_activity_func,
):
    match = re.match(r"^P([A-Z])[A-Z]\d{6}$", reference)
    if not match:
        log_activity_func(f"[ERROR] [get_provider_id_from_reference] Invalid reference format: {reference}")
        raise ValueError(f"[get_provider_id_from_reference] Invalid reference format: {reference}")

    provider_letter = match.group(1)
    if provider_letter in provider_cache:
        return provider_cache[provider_letter]

    conn = connect_database(database_path)
    cursor = conn.cursor()
    try:
        provider_id = retry_operation_func(fetch_provider_id, cursor, provider_letter)
        if provider_id is not None:
            provider_cache[provider_letter] = provider_id
            return provider_id
        log_activity_func(
            f"[ERROR] [get_provider_id_from_reference] Provider ID not found for letter: {provider_letter}"
        )
        raise ValueError(f"Provider ID not found for letter: {provider_letter}")
    finally:
        conn.close()
