from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing.schema import VIDEO_CACHE_SCHEMA
from projects.seller_workspace.services.ebay.media_client import EbayMediaVideo

VIDEO_CACHE_REUSE_MARGIN_SECONDS = 24 * 60 * 60
DEFAULT_VIDEO_TTL_SECONDS = 30 * 24 * 60 * 60


@dataclass(frozen=True)
class CachedEbayVideo:
    account_id: int
    source_sha256: str
    source_url: str
    video_id: str
    status: str
    expiration_date: str
    expires_at: int


class EbayVideoRepository:
    def __init__(self, database: str | Path = DATABASE):
        self.database = database
        with connect_database(self.database) as conn:
            conn.executescript(VIDEO_CACHE_SCHEMA)

    def get_reusable(self, account_id: int, source_sha256: str, *, now: int) -> CachedEbayVideo | None:
        cached = self._get(account_id, source_sha256)
        if cached is None:
            return None
        if cached.status not in {"LIVE", "PROCESSING"}:
            return None
        if cached.expires_at <= now + VIDEO_CACHE_REUSE_MARGIN_SECONDS:
            return None
        return cached

    def _get(self, account_id: int, source_sha256: str) -> CachedEbayVideo | None:
        with connect_database(self.database) as conn:
            row = conn.execute(
                """
                SELECT ebayAccountId, sourceSha256, sourceUrl, videoId,
                       status, expirationDate, expiresAt
                FROM ebayListingVideoCache
                WHERE ebayAccountId = ? AND sourceSha256 = ?
                """,
                (account_id, source_sha256),
            ).fetchone()
        return _cached_video_from_row(row) if row else None

    def save(
        self,
        account_id: int,
        source_sha256: str,
        source_url: str,
        media_video: EbayMediaVideo,
        *,
        now: int | None = None,
    ) -> CachedEbayVideo:
        if account_id <= 0:
            raise ListingContractError("eBay account ID must be greater than zero")
        if len(source_sha256) != 64:
            raise ListingContractError("source video SHA-256 must contain 64 characters")
        current_time = int(datetime.now(timezone.utc).timestamp()) if now is None else int(now)
        expires_at = _expiration_timestamp(media_video.expiration_date, current_time)
        with connect_database(self.database) as conn:
            conn.execute(
                """
                INSERT INTO ebayListingVideoCache (
                    ebayAccountId, sourceSha256, sourceUrl, videoId,
                    status, expirationDate, expiresAt
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(ebayAccountId, sourceSha256) DO UPDATE SET
                    sourceUrl = excluded.sourceUrl,
                    videoId = excluded.videoId,
                    status = excluded.status,
                    expirationDate = excluded.expirationDate,
                    expiresAt = excluded.expiresAt,
                    updated = strftime('%s', 'now')
                """,
                (
                    account_id,
                    source_sha256,
                    source_url,
                    media_video.video_id,
                    media_video.status,
                    media_video.expiration_date,
                    expires_at,
                ),
            )
        cached = self._get(account_id, source_sha256)
        if cached is None:
            raise ListingContractError("unable to reload cached eBay video")
        return cached


def _expiration_timestamp(value: str, now: int) -> int:
    cleaned = str(value or "").strip()
    if not cleaned:
        return now + DEFAULT_VIDEO_TTL_SECONDS
    try:
        parsed = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise ListingContractError("eBay video expirationDate is invalid") from exc
    if parsed.tzinfo is None:
        raise ListingContractError("eBay video expirationDate must include a timezone")
    return int(parsed.timestamp())


def _cached_video_from_row(row) -> CachedEbayVideo:
    return CachedEbayVideo(
        account_id=int(row[0]),
        source_sha256=str(row[1]),
        source_url=str(row[2]),
        video_id=str(row[3]),
        status=str(row[4]),
        expiration_date=str(row[5]),
        expires_at=int(row[6]),
    )
