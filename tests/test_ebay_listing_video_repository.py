import sqlite3
from projects.seller_workspace.services.ebay.listing.schema import VIDEO_CACHE_SCHEMA, apply_listing_schema_change
from projects.seller_workspace.services.ebay.listing.video_repository import EbayVideoRepository
from projects.seller_workspace.services.ebay.media_client import EbayMediaVideo


def repository(tmp_path):
    database = tmp_path / "database.db"
    apply_listing_schema_change(
        "video-cache-test",
        "CREATE TABLE ebayAccounts (id INTEGER PRIMARY KEY);" + VIDEO_CACHE_SCHEMA,
        database=database,
        backup_dir=tmp_path / "backups",
    )
    with sqlite3.connect(database) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO ebayAccounts(id) VALUES (1)"
        )
    return EbayVideoRepository(database)


def test_video_cache_is_scoped_by_seller_hash_status_and_expiration(tmp_path):
    repo = repository(tmp_path)
    media = EbayMediaVideo("vid-1", "PROCESSING", "2030-01-01T00:00:00Z")
    cached = repo.save(1, "a" * 64, "https://vevor.example/clip.mp4", media, now=1_700_000_000)

    assert cached.video_id == "vid-1"
    assert repo.get_reusable(1, "a" * 64, now=1_700_000_000) == cached
    assert repo.get_reusable(2, "a" * 64, now=1_700_000_000) is None
    assert repo.get_reusable(1, "b" * 64, now=1_700_000_000) is None
    assert repo.get_reusable(1, "a" * 64, now=cached.expires_at) is None

    repo.save(1, "a" * 64, "https://vevor.example/clip.mp4", EbayMediaVideo("vid-1", "BLOCKED", ""), now=1_700_000_000)
    assert repo.get_reusable(1, "a" * 64, now=1_700_000_000) is None
