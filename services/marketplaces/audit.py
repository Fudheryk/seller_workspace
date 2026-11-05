from __future__ import annotations

import json
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

from projects.seller_workspace.core.database import DATABASE, connect_database
from projects.seller_workspace.services.marketplaces.schema import initialize_marketplace_schema

_SECRET_KEYS = re.compile(
    r"(?i)(authorization|access[_-]?token|refresh[_-]?token|consumer[_-]?key|secret(?:[_-]?key)?)"
)
_BEARER = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+")
_CREDENTIAL_ASSIGNMENT = re.compile(
    r"(?i)\b(access_token|refresh_token|consumer_key|secret_key|authorization)\b\s*[:=]\s*[^\s,;]+"
)
_PERSONAL_KEYS = re.compile(
    r"(?i)(email|phone|telephone|postal_address|street|address_line|recipient|full_name)"
)
_ALLOWED_SUMMARY_KEYS = frozenset(
    {
        "product_count",
        "listing_count",
        "result_count",
        "success_count",
        "failure_count",
        "country_code",
        "site_id",
        "queue_status",
        "retry_after",
        "winning_count",
        "competitor_ahead_count",
        "unknown_count",
    }
)


def scrub_text(value: object, *, maximum: int = 1200) -> str | None:
    if value is None:
        return None
    text = str(value)
    text = _BEARER.sub("Bearer [REDACTED]", text)
    text = _CREDENTIAL_ASSIGNMENT.sub(lambda match: f"{match.group(1)}=[REDACTED]", text)
    return text[:maximum]


def safe_endpoint(value: str) -> str:
    parsed = urlsplit(str(value or ""))
    return parsed.path or "/"


def safe_summary(payload: object) -> dict:
    if not isinstance(payload, dict):
        return {}
    result = {}
    for key, value in payload.items():
        normalized = str(key).strip().lower()
        if _SECRET_KEYS.search(normalized) or _PERSONAL_KEYS.search(normalized):
            continue
        if normalized not in _ALLOWED_SUMMARY_KEYS:
            continue
        if isinstance(value, (str, int, float, bool)) or value is None:
            result[normalized] = scrub_text(value, maximum=200) if isinstance(value, str) else value
    return result


def record_api_call(
    *,
    shop_id: int,
    marketplace: str,
    market_code: str,
    environment: str,
    operation: str,
    method: str,
    endpoint: str,
    duration_ms: int,
    skus=(),
    payload_summary: dict | None = None,
    http_status: int | None = None,
    attempt: int = 1,
    request_id: str | None = None,
    queue_id: str | None = None,
    error_codes=(),
    error_message: str | None = None,
    operation_id: str | None = None,
    created_at: int | None = None,
    database: str | Path = DATABASE,
) -> int:
    initialize_marketplace_schema(database)
    normalized_skus = tuple(dict.fromkeys(str(value).strip() for value in skus if str(value).strip()))
    stored_skus = normalized_skus[:100]
    timestamp = int(time.time()) if created_at is None else int(created_at)
    with connect_database(database) as conn:
        cursor = conn.execute(
            """
            INSERT INTO marketplaceApiCalls (
                operationId, shopId, marketplace, marketCode, environment,
                operation, method, endpoint, skuCount, skusJson,
                payloadSummaryJson, httpStatus, durationMs, attempt,
                requestId, queueId, errorCodesJson, errorMessage, created
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                operation_id,
                int(shop_id),
                str(marketplace).upper(),
                str(market_code).lower(),
                str(environment).lower(),
                str(operation),
                str(method).upper(),
                safe_endpoint(endpoint),
                len(normalized_skus),
                json.dumps(stored_skus, separators=(",", ":")),
                json.dumps(safe_summary(payload_summary or {}), separators=(",", ":")),
                http_status,
                max(0, int(duration_ms)),
                max(1, int(attempt)),
                scrub_text(request_id, maximum=200),
                scrub_text(queue_id, maximum=200),
                json.dumps(
                    tuple(scrub_text(value, maximum=120) for value in error_codes if value),
                    separators=(",", ":"),
                ),
                scrub_text(error_message),
                timestamp,
            ),
        )
        return int(cursor.lastrowid)

