import sqlite3
from collections import deque

import projects.seller_workspace.product.crawler as CR
import projects.seller_workspace.product.crawler_user_agents as UA


def test_crawler_helpers_and_existing_links(tmp_path):
    db_path = tmp_path / "database.db"
    conn = sqlite3.connect(db_path)
    conn.executescript("""
        CREATE TABLE products (url TEXT);
        INSERT INTO products VALUES ('https://vevor.co.uk/item-1-p_1');
        INSERT INTO products VALUES ('https://vevor.co.uk/item-2-p_2');
        """)
    conn.commit()
    conn.close()

    assert CR.is_same_domain("https://vevor.co.uk/category", "vevor.co.uk")
    assert CR.is_same_domain("https://www.vevor.co.uk/category", "vevor.co.uk")
    assert not CR.is_same_domain("https://example.com/category", "vevor.co.uk")
    assert CR.get_catalog_id_from_url("https://vevor.co.uk/item-1-p_1") == 3
    assert CR.get_catalog_id_from_url("https://unknown.test/item") is None
    assert CR.read_existing_links(str(db_path)) == {
        "https://vevor.co.uk/item-1-p_1",
        "https://vevor.co.uk/item-2-p_2",
    }


def test_delete_tables_clears_crawler_tables(tmp_path, monkeypatch):
    db_path = tmp_path / "database.db"
    conn = sqlite3.connect(db_path)
    conn.executescript("""
        CREATE TABLE products (id INTEGER PRIMARY KEY AUTOINCREMENT, url TEXT);
        CREATE TABLE trackings (id INTEGER PRIMARY KEY AUTOINCREMENT);
        CREATE TABLE catalogProduct (id INTEGER PRIMARY KEY AUTOINCREMENT);
        INSERT INTO products (url) VALUES ('https://vevor.co.uk/item-p_1');
        INSERT INTO trackings DEFAULT VALUES;
        INSERT INTO catalogProduct DEFAULT VALUES;
        """)
    conn.commit()
    conn.close()

    monkeypatch.setattr(CR, "DATABASE", str(db_path))

    CR.delete_tables()

    conn = sqlite3.connect(db_path)
    assert conn.execute("SELECT COUNT(*) FROM products").fetchone() == (0,)
    assert conn.execute("SELECT COUNT(*) FROM trackings").fetchone() == (0,)
    assert conn.execute("SELECT COUNT(*) FROM catalogProduct").fetchone() == (0,)
    conn.close()


def test_read_existing_links_returns_empty_on_sql_error(tmp_path, monkeypatch):
    db_path = tmp_path / "database.db"
    sqlite3.connect(db_path).close()
    monkeypatch.setattr(CR, "console", lambda *args, **kwargs: None)

    assert CR.read_existing_links(str(db_path)) == set()


def test_generate_user_agent_mobile_and_desktop(monkeypatch):
    monkeypatch.setattr(UA.random, "choice", lambda values: values[0])

    mobile = UA.generate_user_agent(browse_desktop=False)
    desktop = UA.generate_user_agent(browse_desktop=True)

    assert "Mobile Safari" in mobile
    assert "Windows NT" in desktop


def test_get_all_links_retries_and_resolves_urls(monkeypatch):
    class FakeResponse:
        def __init__(self, status_code, content):
            self.status_code = status_code
            self.content = content

    class FakeSession:
        def __init__(self):
            self.calls = 0

        def get(self, url, headers):
            self.calls += 1
            if self.calls == 1:
                return FakeResponse(500, b"")
            return FakeResponse(
                200,
                b"<a href='/category'></a><a href='https://vevor.co.uk/item-p_1'></a>",
            )

    fake_session = FakeSession()
    monkeypatch.setattr(CR, "http_session", fake_session)
    monkeypatch.setattr(CR, "generate_user_agent", lambda browse_desktop=False: "agent")
    monkeypatch.setattr(CR.time, "sleep", lambda *_: None)
    monkeypatch.setattr(CR, "MAX_ATTEMPTS", 2)

    links = CR.get_all_links("https://vevor.co.uk/root", {"browse_desktop": True})

    assert fake_session.calls == 2
    assert links == [
        "https://vevor.co.uk/category",
        "https://vevor.co.uk/item-p_1",
    ]


def test_get_all_links_returns_empty_after_request_errors(monkeypatch):
    class FailingSession:
        def get(self, url, headers):
            raise CR.requests.RequestException("boom")

    monkeypatch.setattr(CR, "http_session", FailingSession())
    monkeypatch.setattr(CR, "generate_user_agent", lambda browse_desktop=False: "agent")
    monkeypatch.setattr(CR.time, "sleep", lambda *_: None)
    monkeypatch.setattr(CR, "MAX_ATTEMPTS", 2)

    assert CR.get_all_links("https://vevor.co.uk/root", {"browse_desktop": True}) == []


def test_process_page_discovers_products_and_batches_insert(monkeypatch):
    inserted = []
    CR.visited_urls_batch.clear()
    monkeypatch.setattr(CR, "console", lambda *args, **kwargs: None)
    monkeypatch.setattr(CR.product_records, "insert_products", lambda pairs: inserted.extend(pairs))
    monkeypatch.setattr(CR, "BATCH_SIZE", 2)
    monkeypatch.setitem(
        CR.DOMAINS,
        "example.com",
        {"catalogId": 99},
    )
    monkeypatch.setattr(
        CR,
        "get_all_links",
        lambda url, config: [
            "https://example.com/category",
            "https://example.com/product-p_1",
            "https://example.com/product-p_2",
            "https://external.test/product-p_3",
        ],
    )

    domain_config = {
        "domain": "example.com",
        "browse_desktop": True,
        "is_category_link": lambda url: "category" in url,
        "is_product_link": lambda url: "product" in url,
    }
    to_visit = deque()
    existing_links = {"https://example.com/product-p_1"}
    batch_count = [1]

    CR.process_page(
        "https://example.com/root",
        domain_config,
        to_visit,
        existing_links,
        CR.threading.Lock(),
        [],
        CR.threading.Lock(),
        batch_count,
        CR.threading.Event(),
    )

    assert list(to_visit) == ["https://example.com/category"]
    assert inserted == [("https://example.com/product-p_2", 99)]
    assert "https://example.com/root" in CR.visited_urls_batch


def test_process_page_can_stop_before_work():
    stop = CR.threading.Event()
    stop.set()

    assert (
        CR.process_page(
            "https://example.com/root",
            {},
            deque(),
            set(),
            CR.threading.Lock(),
            [],
            CR.threading.Lock(),
            [0],
            stop,
        )
        is None
    )


def test_process_page_raises_when_test_limit_reached(monkeypatch):
    CR.visited_urls_batch.clear()
    monkeypatch.setattr(CR, "console", lambda *args, **kwargs: None)
    monkeypatch.setattr(CR, "get_all_links", lambda url, config: ["https://example.net/product-p_9"])
    monkeypatch.setitem(CR.DOMAINS, "example.net", {"catalogId": 8})
    monkeypatch.setattr(CR, "IS_TEST_MODE", True)
    monkeypatch.setattr(CR, "MAX_URLS_TEST", 1)
    stop = CR.threading.Event()

    try:
        CR.process_page(
            "https://example.net/root",
            {
                "domain": "example.net",
                "browse_desktop": True,
                "is_category_link": lambda url: False,
                "is_product_link": lambda url: True,
            },
            deque(),
            set(),
            CR.threading.Lock(),
            [],
            CR.threading.Lock(),
            [0],
            stop,
        )
    except CR.TestModeLimitReached:
        pass
    else:
        raise AssertionError("TestModeLimitReached was not raised")

    assert stop.is_set()


def test_url_queue_helpers():
    queue = deque(["https://example.test/one"])
    assert CR.is_url_in_block("https://example.test/one", queue)
    assert CR.get_next_url(queue) == "https://example.test/one"
    assert CR.get_next_url(queue) is None


def test_crawl_website_flushes_remaining_products(monkeypatch):
    inserted_batches = []
    CR.visited_urls_batch.clear()
    monkeypatch.setattr(CR, "console", lambda *args, **kwargs: None)
    monkeypatch.setattr(CR.product_records, "insert_products", lambda pairs: inserted_batches.append(list(pairs)))
    monkeypatch.setattr(CR.LLW, "wait_for_unlock", lambda *args, **kwargs: None)
    monkeypatch.setattr(CR, "read_existing_links", lambda database: set())
    monkeypatch.setattr(CR, "NUMBER_THREADS", 1)
    monkeypatch.setattr(CR, "BATCH_SIZE", 99)
    monkeypatch.setitem(
        CR.DOMAINS,
        "example.org",
        {
            "catalogId": 12,
            "start_url": "https://example.org",
            "browse_desktop": True,
            "is_category_link": lambda url: False,
            "is_product_link": lambda url: "product" in url,
        },
    )
    monkeypatch.setattr(
        CR,
        "get_all_links",
        lambda url, config: ["https://example.org/product-p_4"],
    )

    CR.crawl_website("example.org")

    assert inserted_batches == [[("https://example.org/product-p_4", 12)]]


def test_main_runs_crawl_under_lock(monkeypatch):
    calls = []
    monkeypatch.setattr(CR, "DOMAINS", {"example.org": {}})
    monkeypatch.setattr(CR, "crawl_website", lambda domain: calls.append(("crawl", domain)))
    monkeypatch.setattr(CR.LLW, "check_existing_lock", lambda lock: False)
    monkeypatch.setattr(CR.LLW, "create_lock", lambda lock, status: True)
    monkeypatch.setattr(CR.LLW, "remove_lock", lambda lock: calls.append(("remove", lock)))
    monkeypatch.setattr(CR, "start_monitoring_thread", lambda lock: calls.append(("monitor", lock)))
    monkeypatch.setattr(CR, "console", lambda *args, **kwargs: None)
    monkeypatch.setattr(CR.time, "time", lambda: 100.0)

    CR.main()

    assert calls == [
        ("monitor", CR.LLW.LOCK_CRAWLER),
        ("crawl", "example.org"),
        ("remove", CR.LLW.LOCK_CRAWLER),
    ]


def test_main_handles_test_limit_and_runtime_error(monkeypatch):
    calls = []
    monkeypatch.setattr(CR, "DOMAINS", {"limit.test": {}, "error.test": {}})
    monkeypatch.setattr(CR.LLW, "check_existing_lock", lambda lock: False)
    monkeypatch.setattr(CR.LLW, "create_lock", lambda lock, status: True)
    monkeypatch.setattr(CR.LLW, "remove_lock", lambda lock: calls.append(("remove", lock)))
    monkeypatch.setattr(CR, "start_monitoring_thread", lambda lock: None)
    monkeypatch.setattr(CR, "console", lambda *args, **kwargs: None)
    monkeypatch.setattr(CR.time, "time", lambda: 100.0)

    def stop_on_first_domain(domain):
        raise CR.TestModeLimitReached()

    monkeypatch.setattr(CR, "crawl_website", stop_on_first_domain)
    CR.main()
    assert calls == [("remove", CR.LLW.LOCK_CRAWLER)]

    calls.clear()

    def fail(domain):
        raise RuntimeError("boom")

    monkeypatch.setattr(CR, "crawl_website", fail)
    monkeypatch.setattr(CR.traceback, "print_exc", lambda: calls.append(("traceback", None)))
    CR.main()
    assert calls == [
        ("traceback", None),
        ("remove", CR.LLW.LOCK_CRAWLER),
    ]
