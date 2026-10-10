import sqlite3

import projects.seller_workspace.sheets.shop_repository as SS


def test_shop_metadata_reads_sqlite_database(tmp_path, monkeypatch):
    monkeypatch.setattr(SS, "console", lambda *args, **kwargs: None)
    monkeypatch.setattr(SS, "get_shop_timezone", lambda shop_id: "UTC")
    db_path = tmp_path / "database.db"
    conn = sqlite3.connect(db_path)
    conn.executescript("""
        CREATE TABLE shopParameters (shopId INTEGER, token TEXT, gsheetId TEXT);
        CREATE TABLE shopCatalog (shopId INTEGER, catalogId INTEGER);
        CREATE TABLE catalogs (id INTEGER, shopId INTEGER);
        CREATE TABLE features (id INTEGER, label TEXT, require TEXT);
        CREATE TABLE shopFeatures (featureId INTEGER, shopId INTEGER, end INTEGER);
        INSERT INTO shopParameters VALUES (7, 'token', 'sheet-id');
        INSERT INTO shopCatalog VALUES (7, 10);
        INSERT INTO shopCatalog VALUES (7, 11);
        INSERT INTO catalogs VALUES (10, 7);
        INSERT INTO features VALUES (1, 'Access', '');
        INSERT INTO shopFeatures VALUES (1, 7, 1893456000);
        """)
    conn.commit()
    conn.close()
    monkeypatch.setattr(SS, "DATABASE", str(db_path))

    assert SS.get_shop_token(7) == "token"
    assert SS.get_shop_spreadsheet(7) == "sheet-id"
    assert SS.get_shop_catalog_ids(7) == [11]
    assert SS.get_shop_features(7) == [["Access", "ACTIF", "01-01-2030", ""]]


def test_shop_metadata_returns_none_on_missing_values(tmp_path, monkeypatch):
    monkeypatch.setattr(SS, "console", lambda *args, **kwargs: None)
    db_path = tmp_path / "database.db"
    conn = sqlite3.connect(db_path)
    conn.executescript("CREATE TABLE shopParameters (shopId INTEGER, token TEXT, gsheetId TEXT);")
    conn.commit()
    conn.close()
    monkeypatch.setattr(SS, "DATABASE", str(db_path))

    assert SS.get_shop_token(7) is None
    assert SS.get_shop_spreadsheet(7) is None


def test_shop_metadata_returns_none_on_query_errors(tmp_path, monkeypatch):
    monkeypatch.setattr(SS, "console", lambda *args, **kwargs: None)
    db_path = tmp_path / "database.db"
    sqlite3.connect(db_path).close()
    monkeypatch.setattr(SS, "DATABASE", str(db_path))

    assert SS.get_shop_token(7) is None
    assert SS.get_shop_spreadsheet(7) is None


def test_get_shop_features_formats_inactive_feature(tmp_path, monkeypatch):
    monkeypatch.setattr(SS, "console", lambda *args, **kwargs: None)
    monkeypatch.setattr(SS, "get_shop_timezone", lambda shop_id: "UTC")
    db_path = tmp_path / "database.db"
    conn = sqlite3.connect(db_path)
    conn.executescript("""
        CREATE TABLE features (id INTEGER, label TEXT, require TEXT);
        CREATE TABLE shopFeatures (featureId INTEGER, shopId INTEGER, end INTEGER);
        INSERT INTO features VALUES (1, 'Access', 'Prereq');
        INSERT INTO shopFeatures VALUES (1, 7, NULL);
        """)
    conn.commit()
    conn.close()
    monkeypatch.setattr(SS, "DATABASE", str(db_path))

    assert SS.get_shop_features(7) == [["Access", "INACTIF", "", "Prereq"]]


def test_get_shop_catalog_ids_returns_none_on_query_error(tmp_path, monkeypatch):
    monkeypatch.setattr(SS, "console", lambda *args, **kwargs: None)
    db_path = tmp_path / "database.db"
    sqlite3.connect(db_path).close()
    monkeypatch.setattr(SS, "DATABASE", str(db_path))

    assert SS.get_shop_catalog_ids(7) is None
