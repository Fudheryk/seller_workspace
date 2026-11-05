import sqlite3
from projects.seller_workspace.services.ebay.listing.image_repository import EbayImageRepository
from projects.seller_workspace.services.ebay.listing.schema import IMAGE_CACHE_SCHEMA, apply_listing_schema_change
from projects.seller_workspace.services.ebay.media_client import EbayMediaImage


def repository(tmp_path):
    database = tmp_path / "database.db"
    apply_listing_schema_change(
        "image-cache-test",
        "CREATE TABLE ebayAccounts (id INTEGER PRIMARY KEY);" + IMAGE_CACHE_SCHEMA,
        database=database,
        backup_dir=tmp_path / "backups",
    )
    with sqlite3.connect(database) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO ebayAccounts(id) VALUES (1)"
        )
    return EbayImageRepository(database)


def test_image_cache_is_scoped_by_seller_hash_and_expiration(tmp_path):
    repo = repository(tmp_path)
    media = EbayMediaImage(
        "image-1",
        "https://i.ebayimg.com/images/g/example/s-l1600.jpg",
        "2030-01-01T00:00:00Z",
    )
    cached = repo.save(1, "a" * 64, "https://images.example/main.jpg", media)

    assert cached.account_id == 1
    assert repo.get_reusable(1, "a" * 64, now=1_800_000_000) == cached
    assert repo.get_reusable(2, "a" * 64, now=1_800_000_000) is None
    assert repo.get_reusable(1, "b" * 64, now=1_800_000_000) is None
    assert repo.get_reusable(1, "a" * 64, now=cached.expires_at) is None


def test_image_cache_upserts_refreshed_ebay_url(tmp_path):
    repo = repository(tmp_path)
    first = EbayMediaImage("old", "https://i.ebayimg.com/old.jpg", "2029-01-01T00:00:00Z")
    second = EbayMediaImage("new", "https://i.ebayimg.com/new.jpg", "2030-01-01T00:00:00Z")

    repo.save(1, "a" * 64, "https://images.example/old.jpg", first)
    refreshed = repo.save(1, "a" * 64, "https://images.example/new.jpg", second)

    assert refreshed.image_id == "new"
    assert refreshed.source_url.endswith("new.jpg")


def test_image_cache_resolves_pending_urls_to_ordered_source_hashes(tmp_path):
    repo = repository(tmp_path)
    repo.save(
        1,
        "a" * 64,
        "https://images.example/a.jpg",
        EbayMediaImage("a", "https://i.ebayimg.com/a.jpg", "2030-01-01T00:00:00Z"),
    )
    repo.save(
        1,
        "b" * 64,
        "https://images.example/b.jpg",
        EbayMediaImage("b", "https://i.ebayimg.com/b.jpg", "2030-01-01T00:00:00Z"),
    )

    assert repo.source_hashes_for_ebay_urls(
        1,
        ["https://i.ebayimg.com/b.jpg", "https://i.ebayimg.com/a.jpg"],
    ) == ("b" * 64, "a" * 64)
    assert repo.source_hashes_for_ebay_urls(
        1, ["https://i.ebayimg.com/missing.jpg"]
    ) is None
