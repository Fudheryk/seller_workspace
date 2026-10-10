import sqlite3
import threading
import time
import traceback
from collections import deque
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

import projects.seller_workspace.core.lock_watch as LLW
import projects.seller_workspace.core.product_records as product_records
from projects.seller_workspace.core.logging import LogLevel, console
from projects.seller_workspace.core.paths import DATABASE_PATH
from projects.seller_workspace.product.crawler_config import DOMAINS
from projects.seller_workspace.product.crawler_user_agents import generate_user_agent
from projects.seller_workspace.services.monitor import start_monitoring_thread

IS_TEST_MODE = False

# Chemin de la base de données SQLite
DATABASE = str(DATABASE_PATH)

# Taille des lots pour l'insertion en base de données
BATCH_SIZE = 2

# Nombre de threads à utiliser pour le crawling
NUMBER_THREADS = 5

# Nombre maximum d'URLs à tester en mode de test
MAX_URLS_TEST = 200

# Nombre maximum de tentatives pour récupérer une page
MAX_ATTEMPTS = 10

# Cache pour les lignes du fichier
to_visit_urls_lock = threading.Lock()
visited_urls_lock = threading.Lock()
to_visit = []
visited_urls_batch = []

# Création d'une session HTTP globale pour réutiliser la connexion TCP
http_session = requests.Session()


# Vérifie si l'URL donnée appartient au même domaine que le domaine donné
def is_same_domain(url, domain):
    parsed_url = urlparse(url)
    return parsed_url.netloc == domain or parsed_url.netloc == f"www.{domain}"


def get_catalog_id_from_url(url):
    domain = urlparse(url).netloc.removeprefix("www.")
    domain_info = DOMAINS.get(domain)
    if domain_info:
        return domain_info["catalogId"]
    else:
        return None


def delete_tables():
    conn = sqlite3.connect(DATABASE)
    cursor = conn.cursor()
    try:
        cursor.execute("DELETE FROM products;")
        cursor.execute("DELETE FROM SQLITE_SEQUENCE WHERE name='products';")
        cursor.execute("DELETE FROM trackings;")
        cursor.execute("DELETE FROM SQLITE_SEQUENCE WHERE name='trackings';")
        cursor.execute("DELETE FROM catalogProduct;")
        cursor.execute("DELETE FROM SQLITE_SEQUENCE WHERE name='catalogProduct';")
        conn.commit()
    except sqlite3.Error as e:
        console(LogLevel.ERROR, f"An error occurred while deleting tables: {e}")
    finally:
        conn.close()


# Lit les liens existants depuis la base de données
def read_existing_links(database_path):
    links = set()
    conn = sqlite3.connect(database_path)
    cursor = conn.cursor()

    try:
        cursor.execute("SELECT url FROM products;")
        rows = cursor.fetchall()
        for row in rows:
            if row:
                links.add(row[0])
    except sqlite3.Error as e:
        console(LogLevel.ERROR, f"An error occurred: {e}")
    finally:
        conn.close()

    return links


def get_all_links(url, domain_config):
    attempt = 0
    while attempt < MAX_ATTEMPTS:
        user_agent = generate_user_agent(browse_desktop=domain_config["browse_desktop"])
        headers = {"User-Agent": user_agent}
        try:
            response = http_session.get(url, headers=headers)
            if response.status_code == 200:
                soup = BeautifulSoup(response.content, "html.parser")
                links = [urljoin(url, link.get("href")) for link in soup.find_all("a", href=True)]
                return links
            else:
                attempt += 1
                time.sleep(1)
        except requests.RequestException:
            attempt += 1
            time.sleep(1)
    return []


class TestModeLimitReached(Exception):
    pass


def is_url_visited(url):
    with visited_urls_lock:
        if url in visited_urls_batch:
            return True
    return False


def is_url_to_visit(url):
    with to_visit_urls_lock:
        if url in to_visit:
            return True
        else:
            return False


# Fonction pour vérifier si une URL est visitée dans un bloc donné
def is_url_in_block(url, block):
    return url in block


def add_url_to_visited(visited_urls_batch, url):
    with visited_urls_lock:
        visited_urls_batch.append(url)


def process_page(
    url,
    domain_config,
    to_visit,
    existing_links,
    existing_links_lock,
    url_catalog_pairs,
    url_catalog_pairs_lock,
    batch_count,
    stop_crawling,
):
    if stop_crawling.is_set():
        return

    console(LogLevel.INFO, f"Processing page: {url}", False)
    links = get_all_links(url, domain_config)
    console(LogLevel.INFO, f"Found {len(links)} links on page {url}", False)
    local_categories = []
    local_products = []

    for link in links:
        if is_same_domain(link, domain_config["domain"]):
            if domain_config["is_category_link"](link) and not domain_config["is_product_link"](link):
                if not is_url_visited(link) and not is_url_to_visit(link):
                    add_url_to_visited(visited_urls_batch, link)
                    local_categories.append(link)
            elif domain_config["is_product_link"](link):
                local_products.append(link)

    add_urls_to_visit(to_visit, local_categories)

    if local_products:

        with url_catalog_pairs_lock:
            with existing_links_lock:
                for product in local_products:
                    if product not in existing_links:
                        existing_links.add(product)
                        catalogId = get_catalog_id_from_url(product)
                        if catalogId:
                            console(LogLevel.INFO, f"Discovered product: {product}", False)
                            url_catalog_pairs.append((product, catalogId))
                            batch_count[0] += 1

                            if batch_count[0] >= BATCH_SIZE:
                                console(LogLevel.INFO, "Inserting products", False)
                                console(LogLevel.INFO, url_catalog_pairs, False)
                                product_records.insert_products(url_catalog_pairs)
                                url_catalog_pairs.clear()
                                batch_count[0] = 0

    if not is_url_visited(url) and not is_url_to_visit(url):  # Check again after processing
        add_url_to_visited(visited_urls_batch, url)

    if IS_TEST_MODE and len(existing_links) >= MAX_URLS_TEST:
        stop_crawling.set()
        raise TestModeLimitReached()


def get_next_url(to_visit):
    with to_visit_urls_lock:
        if to_visit:
            return to_visit.popleft()
    return None


def add_urls_to_visit(to_visit, urls):
    with to_visit_urls_lock:
        to_visit.extend(urls)


def crawl_website(domain):

    existing_links_lock = threading.Lock()
    url_catalog_pairs_lock = threading.Lock()
    stop_crawling = threading.Event()

    domain_config = DOMAINS[domain]
    start_url = domain_config["start_url"]
    domain_config["domain"] = domain

    if not is_url_visited(start_url):
        add_url_to_visited(visited_urls_batch, start_url)

    to_visit = deque([start_url])
    console(LogLevel.INFO, f"Initial URLs to visit: {len(to_visit)}", False)
    existing_links = read_existing_links(DATABASE)
    url_catalog_pairs = []
    batch_count = [0]

    def worker():
        while to_visit and not stop_crawling.is_set():
            LLW.wait_for_unlock(LLW.LOCK_CRAWLER, "run")
            url = get_next_url(to_visit)
            if url:
                process_page(
                    url,
                    domain_config,
                    to_visit,
                    existing_links,
                    existing_links_lock,
                    url_catalog_pairs,
                    url_catalog_pairs_lock,
                    batch_count,
                    stop_crawling,
                )
                console(LogLevel.INFO, f"Remaining URLs to visit: {len(to_visit)}", False)

    threads = []
    for _ in range(NUMBER_THREADS):
        thread = threading.Thread(target=worker)
        threads.append(thread)
        thread.start()

    for thread in threads:
        thread.join()

    # If remaining batch inserts
    with url_catalog_pairs_lock:
        if url_catalog_pairs:
            product_records.insert_products(url_catalog_pairs)

    console(LogLevel.INFO, f"Finished crawling for domain: {domain_config['start_url']}", False)


def main():

    if not LLW.check_existing_lock(LLW.LOCK_CRAWLER) and LLW.create_lock(LLW.LOCK_CRAWLER, "start"):
        try:
            start_time = time.time()
            start_monitoring_thread(LLW.LOCK_CRAWLER)
            try:
                for domain in DOMAINS:
                    console(LogLevel.INFO, f"Starting crawling for domain: {domain}", False)
                    crawl_website(domain)
            except TestModeLimitReached:
                console(LogLevel.INFO, "Test mode limit reached. Exiting.")
            except Exception as e:
                traceback.print_exc()
                console(LogLevel.ERROR, f"Critical error in main execution: {str(e)}")

            end_time = time.time()
            execution_time = end_time - start_time
            console(LogLevel.INFO, f"Script execution time: {execution_time}", False)
        finally:
            LLW.remove_lock(LLW.LOCK_CRAWLER)


if __name__ == "__main__":
    main()
