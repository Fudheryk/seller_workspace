import sqlite3

import projects.seller_workspace.shop.export as export


def test_affected_product_rows_keep_canonical_ebay_deduplication(monkeypatch, tmp_path):
    path = tmp_path / "database.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE listings (shopId INTEGER, productId INTEGER, ebayId TEXT)")
        conn.executemany(
            "INSERT INTO listings VALUES (?, ?, ?)",
            [(11, 42, "123"), (11, 43, "456"), (12, 42, "999")],
        )
    monkeypatch.setattr(export, "DATABASE", str(path))
    monkeypatch.setattr(
        export,
        "get_shop_update_rows",
        lambda shop_id: [
            ("Revise", "123", 2, 9.99),
            ("Revise", "456", 1, 19.99),
        ],
    )

    assert export.get_shop_update_rows_for_products(11, [42]) == [("Revise", "123", 2, 9.99)]
