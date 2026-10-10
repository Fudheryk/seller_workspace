import sqlite3
from queue import Queue

import projects.seller_workspace.product.persistence as PP


def _init_db(path):
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE trackings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            productId INTEGER,
            available INTEGER,
            updated INTEGER
        );
        CREATE TABLE products (
            id INTEGER PRIMARY KEY,
            price REAL,
            quantity INTEGER,
            title TEXT,
            online INTEGER,
            updated INTEGER
        );
        INSERT INTO products VALUES (1, 0, 0, 'old', 1, 0);
        """)
    conn.commit()
    conn.close()


def test_memory_to_database_insert_update_tracking_and_product(tmp_path, monkeypatch):
    db_path = tmp_path / "database.db"
    _init_db(db_path)
    monkeypatch.setattr(PP, "DATABASE", str(db_path))
    monkeypatch.setattr(PP, "console", lambda *args, **kwargs: None)

    PP.memory_to_database(PP.INSERT_TRACKING_QUERY, [(1, 1)])
    PP.memory_to_database(PP.UPDATE_TRACKING_QUERY, [(123456, 1)])
    PP.memory_to_database(PP.UPDATE_PRODUCT_QUERY, [(9.99, 5, "new title", 0, 999, 1)])

    conn = sqlite3.connect(db_path)
    tracking = conn.execute("SELECT productId, available, updated FROM trackings").fetchone()
    product = conn.execute("SELECT price, quantity, title, online, updated FROM products WHERE id = 1").fetchone()
    conn.close()

    assert tracking == (1, 1, 123456)
    assert product == (9.99, 0, "new title", 0, 999)


def test_amazon_unconfirmed_touch_only_updates_date(tmp_path, monkeypatch):
    db_path = tmp_path / "database.db"
    _init_db(db_path)
    monkeypatch.setattr(PP, "DATABASE", str(db_path))
    monkeypatch.setattr(PP, "console", lambda *args, **kwargs: None)

    PP.memory_to_database(
        PP.UPDATE_PRODUCT_QUERY,
        [(PP.TOUCH_PRODUCT_UPDATED, 123456, 1)],
    )

    conn = sqlite3.connect(db_path)
    product = conn.execute("SELECT price, quantity, title, online, updated FROM products WHERE id = 1").fetchone()
    conn.close()

    assert product == (0.0, 0, "old", 1, 123456)


def test_amazon_not_found_updates_availability_but_preserves_known_title(tmp_path, monkeypatch):
    db_path = tmp_path / "database.db"
    _init_db(db_path)
    monkeypatch.setattr(PP, "DATABASE", str(db_path))
    monkeypatch.setattr(PP, "console", lambda *args, **kwargs: None)

    PP.memory_to_database(
        PP.UPDATE_PRODUCT_QUERY,
        [(0.0, 0, "AMAZON_NOT_FOUND", 0, 123456, 1)],
    )

    with sqlite3.connect(db_path) as conn:
        product = conn.execute("SELECT price, quantity, title, online, updated FROM products WHERE id = 1").fetchone()
    assert product == (0.0, 0, "old", 0, 123456)


def test_unavailable_scrape_without_price_preserves_last_known_supplier_price(tmp_path, monkeypatch):
    db_path = tmp_path / "database.db"
    _init_db(db_path)
    monkeypatch.setattr(PP, "DATABASE", str(db_path))
    monkeypatch.setattr(PP, "console", lambda *args, **kwargs: None)
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE products SET price=42.50 WHERE id=1")

    PP.memory_to_database(PP.UPDATE_PRODUCT_QUERY, [(0.0, 0, "old", 0, 123456, 1)])

    with sqlite3.connect(db_path) as conn:
        assert conn.execute("SELECT price, quantity FROM products WHERE id=1").fetchone() == (42.5, 0)


def test_memory_to_database_handles_empty_and_locked_database(monkeypatch):
    monkeypatch.setattr(PP, "console", lambda *args, **kwargs: None)
    monkeypatch.setattr(PP.time, "sleep", lambda *_: None)

    PP.memory_to_database(PP.INSERT_TRACKING_QUERY, [])

    class LockedConnection:
        def cursor(self):
            raise sqlite3.OperationalError("database is locked")

        def close(self):
            pass

    monkeypatch.setattr(PP.sqlite3, "connect", lambda *_: LockedConnection())
    PP.memory_to_database(PP.INSERT_TRACKING_QUERY, [(1, 1)], retry_attempts=1)


def test_process_queue_flushes_batches(monkeypatch):
    calls = []
    monkeypatch.setattr(PP, "console", lambda *args, **kwargs: None)
    monkeypatch.setattr(PP, "BATCH_SIZE", 2)
    monkeypatch.setattr(PP, "memory_to_database", lambda query_type, data: calls.append((query_type, list(data))))
    queue = Queue()

    queue.put(("a", 1))
    queue.put(("b", 2))
    queue.put(("c", 3))
    queue.put(None)

    PP.process_insert_tracking(queue)

    assert calls == [
        (PP.INSERT_TRACKING_QUERY, [("a", 1), ("b", 2)]),
        (PP.INSERT_TRACKING_QUERY, [("c", 3)]),
    ]


def test_process_queue_marks_task_done_on_errors(monkeypatch):
    monkeypatch.setattr(PP, "console", lambda *args, **kwargs: None)
    queue = Queue()
    queue.put(("bad", 1))

    def fail(*_):
        raise RuntimeError("boom")

    monkeypatch.setattr(queue, "get", fail)

    PP.process_update_product(queue)

    assert queue.unfinished_tasks == 0
