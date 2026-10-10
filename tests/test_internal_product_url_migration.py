import sqlite3

import pytest

from projects.seller_workspace.scripts.maintenance.migrate_internal_product_urls import migrate, migration_plan, platform_domain_plan


def database(tmp_path):
    path = tmp_path / "database.db"
    with sqlite3.connect(path) as conn:
        conn.executescript("""
            CREATE TABLE products (
                id INTEGER PRIMARY KEY,
                url TEXT NOT NULL UNIQUE,
                updated INTEGER DEFAULT (strftime('%s', 'now'))
            );
            CREATE TRIGGER TRG_UPDATE_PRODUCTS
            AFTER UPDATE ON products
            WHEN old.updated <> strftime('%s', 'now')
            BEGIN
                UPDATE products SET updated = strftime('%s', 'now') WHERE id = old.id;
            END;
            CREATE TABLE platforms (id INTEGER PRIMARY KEY, domain TEXT NOT NULL UNIQUE);
            INSERT INTO platforms VALUES (5, 'michevre.chickenkiller.com');
        """)
        conn.executemany(
            "INSERT INTO products (id, url) VALUES (?, ?)",
            [
                (1, "http://michevre.chickenkiller.com:2590/productId/1/skuId/2/currency/GBP/shipTo/UK"),
                (2, "https://example.com/product"),
            ],
        )
    return path


def test_migration_is_backed_up_and_idempotent(tmp_path):
    path = database(tmp_path)
    assert len(migration_plan(path)) == 1

    changed, platform_changed, backup = migrate(path, tmp_path / "backups")
    assert changed == 1
    assert platform_changed == 1
    assert backup is not None and backup.exists()
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT url FROM products WHERE id = 1").fetchone()[0].startswith(
            "https://w3line.pro:2590/"
        )

        assert conn.execute("SELECT domain FROM platforms WHERE id = 5").fetchone()[0] == "w3line.pro"

    assert migrate(path, tmp_path / "backups") == (0, 0, None)


def test_migration_rejects_target_collisions(tmp_path):
    path = database(tmp_path)
    with sqlite3.connect(path) as conn:
        conn.execute(
            "INSERT INTO products (id, url) VALUES (3, ?)",
            ("https://w3line.pro:2590/productId/1/skuId/2/currency/GBP/shipTo/UK",),
        )

    with pytest.raises(ValueError, match="already exists"):
        migration_plan(path)


def test_platform_migration_rejects_target_collision(tmp_path):
    path = database(tmp_path)
    with sqlite3.connect(path) as conn:
        conn.execute("INSERT INTO platforms VALUES (6, 'w3line.pro')")

    with pytest.raises(ValueError, match="platform domain already exists"):
        platform_domain_plan(path)
