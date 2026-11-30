from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class ErrorScope(str, Enum):
    ITEM = "item"
    GLOBAL = "global"


class ErrorAction(str, Enum):
    RETRY = "retry"
    FAIL = "fail"
    NEEDS_ACTION = "needs_action"
    BLOCK_JOB = "block_job"


@dataclass(frozen=True)
class ErrorDecision:
    code: str
    scope: ErrorScope
    action: ErrorAction
    retry_delays_seconds: tuple[int, ...] = ()

    def delay_for_attempt(self, attempt_count: int) -> int | None:
        """Return the delay following a failed, one-based processing attempt."""

        index = max(0, int(attempt_count) - 1)
        if self.action is not ErrorAction.RETRY or index >= len(self.retry_delays_seconds):
            return None
        return self.retry_delays_seconds[index]


def classify_bulk_error(*, code: str | None = None, message: str | None = None) -> ErrorDecision:
    """Classify an error without depending on a provider-specific exception type.

    The ordering is deliberate: authentication/database failures are global,
    while bad source or listing data only affects the current product.
    """

    normalized_code = str(code or "").strip().casefold()
    normalized_message = str(message or "").strip().casefold()
    combined = f"{normalized_code} {normalized_message}"

    if any(token in combined for token in ("oauth_refresh", "invalid_grant", "token revoked")):
        return ErrorDecision("oauth_refresh_failed", ErrorScope.GLOBAL, ErrorAction.BLOCK_JOB)
    if any(token in combined for token in ("database_unavailable", "database is locked", "disk i/o")):
        return ErrorDecision("database_unavailable", ErrorScope.GLOBAL, ErrorAction.BLOCK_JOB)
    if "needs_login" in combined or "connexion chatgpt" in combined:
        # ChatGPT authentication belongs to one browser profile, not to the
        # shared server campaign. Let another connected extension claim work.
        return ErrorDecision(
            "chatgpt_login_required",
            ErrorScope.ITEM,
            ErrorAction.RETRY,
            (30, 120, 600),
        )

    if "captcha" in combined or "robot check" in combined:
        return ErrorDecision(
            "supplier_captcha",
            ErrorScope.ITEM,
            ErrorAction.RETRY,
            (300, 600, 900, 1800, 3600),
        )
    if any(token in combined for token in ("timeout", "timed out", "http 502", "http 503", "http 504")):
        return ErrorDecision(
            "provider_temporary_failure",
            ErrorScope.ITEM,
            ErrorAction.RETRY,
            (30, 120, 600),
        )
    if "http 429" in combined or normalized_code == "429":
        return ErrorDecision(
            "rate_limited",
            ErrorScope.ITEM,
            ErrorAction.RETRY,
            (60, 300, 900),
        )
    if any(
        token in combined
        for token in ("http 500", "http 501", "system error", "25001", "25604")
    ):
        return ErrorDecision(
            "ebay_temporary_failure",
            ErrorScope.ITEM,
            ErrorAction.RETRY,
            (30, 120, 600),
        )
    if any(token in combined for token in ("invalid json", "json invalide", "post_json_failure")):
        return ErrorDecision("llm_invalid_json", ErrorScope.ITEM, ErrorAction.RETRY, (5, 5))
    if any(token in combined for token in ("prompt_retry_exhausted", "step_retry_exhausted")):
        return ErrorDecision("llm_retries_exhausted", ErrorScope.ITEM, ErrorAction.NEEDS_ACTION)
    if "operator_action_required" in combined:
        return ErrorDecision("operator_action_required", ErrorScope.ITEM, ErrorAction.NEEDS_ACTION)
    if "source_redirect_requires_confirmation" in combined:
        return ErrorDecision(
            "source_redirect_requires_confirmation",
            ErrorScope.ITEM,
            ErrorAction.NEEDS_ACTION,
        )
    if (
        "supplier_product_readd_confirmation_required" in combined
        or "supplier product was previously removed" in combined
        or "confirmation requise" in combined and "retir" in combined
    ):
        return ErrorDecision(
            "supplier_product_readd_confirmation_required",
            ErrorScope.ITEM,
            ErrorAction.NEEDS_ACTION,
        )
    if any(token in combined for token in ("validation", "aspect_missing", "evidence_not_found")):
        return ErrorDecision("listing_validation_failed", ErrorScope.ITEM, ErrorAction.NEEDS_ACTION)
    if any(token in combined for token in ("http 404", "not found", "page indisponible")):
        return ErrorDecision("source_not_found", ErrorScope.ITEM, ErrorAction.FAIL)

    return ErrorDecision("item_processing_failed", ErrorScope.ITEM, ErrorAction.FAIL)
