from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.media_client import EbayMediaImage

IMAGE_CACHE_REUSE_MARGIN_SECONDS = 24 * 60 * 60


@dataclass(frozen=True)
class CachedEbayImage:
    account_id: int
    source_sha256: str
    source_url: str
    image_id: str
    ebay_url: str
    expiration_date: str
    expires_at: int


class EbayImageRepository:
    def __init__(self, database: str | Path = DATABASE):
        self.database = database

    def get_reusable(self, account_id: int, source_sha256: str, *, now: int) -> CachedEbayImage | None:
        with connect_database(self.database) as conn:
            row = conn.execute(
                """
                SELECT ebayAccountId, sourceSha256, sourceUrl, imageId,
                       ebayUrl, expirationDate, expiresAt
                FROM ebayListingImageCache
                WHERE ebayAccountId = ? AND sourceSha256 = ? AND expiresAt > ?
                """,
                (account_id, source_sha256, now + IMAGE_CACHE_REUSE_MARGIN_SECONDS),
            ).fetchone()
        return _cached_image_from_row(row) if row else None

    def save(
        self,
        account_id: int,
        source_sha256: str,
        source_url: str,
        media_image: EbayMediaImage,
    ) -> CachedEbayImage:
        if account_id <= 0:
            raise ListingContractError("eBay account ID must be greater than zero")
        if len(source_sha256) != 64:
            raise ListingContractError("source image SHA-256 must contain 64 characters")
        expires_at = _parse_expiration_date(media_image.expiration_date)
        with connect_database(self.database) as conn:
            conn.execute(
                """
                INSERT INTO ebayListingImageCache (
                    ebayAccountId, sourceSha256, sourceUrl, imageId,
                    ebayUrl, expirationDate, expiresAt
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(ebayAccountId, sourceSha256) DO UPDATE SET
                    sourceUrl = excluded.sourceUrl,
                    imageId = excluded.imageId,
                    ebayUrl = excluded.ebayUrl,
                    expirationDate = excluded.expirationDate,
                    expiresAt = excluded.expiresAt,
                    updated = strftime('%s', 'now')
                """,
                (
                    account_id,
                    source_sha256,
                    source_url,
                    media_image.image_id,
                    media_image.image_url,
                    media_image.expiration_date,
                    expires_at,
                ),
            )
        cached = self.get_reusable(account_id, source_sha256, now=0)
        if cached is None:
            raise ListingContractError("unable to reload cached eBay image")
        return cached

    def source_hashes_for_ebay_urls(
        self, account_id: int, ebay_urls: tuple[str, ...] | list[str]
    ) -> tuple[str, ...] | None:
        """Resolve the immutable source hashes behind an audited pending payload."""

        urls = tuple(str(value) for value in ebay_urls)
        if not urls:
            return ()
        placeholders = ",".join("?" for _ in urls)
        with connect_database(self.database) as conn:
            rows = conn.execute(
                f"""SELECT ebayUrl, sourceSha256 FROM ebayListingImageCache
                    WHERE ebayAccountId=? AND ebayUrl IN ({placeholders})""",
                (int(account_id), *urls),
            ).fetchall()
        hashes = {str(row[0]): str(row[1]) for row in rows}
        if any(url not in hashes for url in urls):
            return None
        return tuple(hashes[url] for url in urls)


def _parse_expiration_date(value: str) -> int:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise ListingContractError("eBay image expirationDate is invalid") from exc
    if parsed.tzinfo is None:
        raise ListingContractError("eBay image expirationDate must include a timezone")
    return int(parsed.timestamp())


def _cached_image_from_row(row) -> CachedEbayImage:
    return CachedEbayImage(
        account_id=int(row[0]),
        source_sha256=str(row[1]),
        source_url=str(row[2]),
        image_id=str(row[3]),
        ebay_url=str(row[4]),
        expiration_date=str(row[5]),
        expires_at=int(row[6]),
    )
