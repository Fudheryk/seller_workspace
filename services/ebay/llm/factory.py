from pathlib import Path

from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.llm.base import ListingLlmProvider
from projects.seller_workspace.services.ebay.llm.mock_provider import MockListingLlmProvider
from projects.seller_workspace.services.ebay.llm.openai_provider import OpenAiListingLlmProvider


def create_listing_llm_provider(
    mode: str,
    *,
    category_response_path: str | Path | None = None,
    listing_response_path: str | Path | None = None,
    api_key: str = "",
    category_model: str = "gpt-5.4-nano",
    fields_model: str = "gpt-5.4-nano",
    fallback_model: str | None = "gpt-5.4-mini",
    timeout_seconds: float = 30.0,
) -> ListingLlmProvider:
    """Build the configured provider without silently changing execution mode."""

    normalized_mode = mode.strip().lower()
    if normalized_mode == "mock":
        if category_response_path is None or listing_response_path is None:
            raise ListingContractError("mock mode requires category and listing response JSON files")
        return MockListingLlmProvider(category_response_path, listing_response_path)
    if normalized_mode == "api":
        return OpenAiListingLlmProvider(
            api_key=api_key,
            category_model=category_model,
            fields_model=fields_model,
            fallback_model=fallback_model,
            timeout_seconds=timeout_seconds,
        )
    raise ListingContractError(f"unsupported EBAY_LISTING_LLM_MODE: {mode}")
