import json
import re
from copy import deepcopy
from pathlib import Path

from projects.seller_workspace.services.ebay.listing.models import (
    CategoryResolution,
    CategoryResolutionRequest,
    ListingContractError,
    ListingPreparationRequest,
    ListingProposal,
    parse_category_resolution,
)
from projects.seller_workspace.services.ebay.llm.base import ListingLlmCallMetadata, ListingLlmProvider
from projects.seller_workspace.services.ebay.llm.fields_response import (
    parse_listing_fields_response,
)


def _read_json_object(path: Path, label: str) -> dict:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ListingContractError(f"{label} file does not exist: {path}") from exc
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ListingContractError(f"unable to read {label} JSON: {path}") from exc
    if not isinstance(payload, dict):
        raise ListingContractError(f"{label} JSON root must be an object")
    return payload


_MARKDOWN_HTTPS_LINK = re.compile(r"^\[[^\]]*\]\((https://[^)\s]+)\)(.*)$")


def _restore_candidate_image(value: object, candidate_images: tuple[str, ...]) -> object:
    """Repair Chat-rendered Markdown only when it resolves to a source image."""

    if not isinstance(value, str) or value in candidate_images:
        return value
    match = _MARKDOWN_HTTPS_LINK.fullmatch(value.strip())
    if match is None:
        return value
    reconstructed = match.group(1) + match.group(2)
    variants = (reconstructed, reconstructed.replace("*", "_"))
    return next((candidate for candidate in candidate_images if candidate in variants), value)


def _restore_manual_candidate_images(payload: dict, request: ListingPreparationRequest) -> dict:
    """Normalize manual Chat copy artifacts without accepting unknown URLs."""

    candidate_images = request.source.images
    images = payload.get("images")
    if isinstance(images, list):
        payload["images"] = [_restore_candidate_image(value, candidate_images) for value in images]
    if "primary_image" in payload:
        payload["primary_image"] = _restore_candidate_image(
            payload.get("primary_image"), candidate_images
        )
    return payload


class MockListingLlmProvider(ListingLlmProvider):
    """Read developer-authored responses while exercising production contracts."""

    def __init__(self, category_response_path: str | Path, listing_response_path: str | Path):
        self.category_response_path = Path(category_response_path)
        self.listing_response_path = Path(listing_response_path)
        self.call_history: list[ListingLlmCallMetadata] = []

    def resolve_category(self, request: CategoryResolutionRequest) -> CategoryResolution:
        del request
        result = parse_category_resolution(_read_json_object(self.category_response_path, "category response"))
        self.call_history.append(ListingLlmCallMetadata("CATEGORY", "mock", "manual-json", "mock"))
        return result

    def prepare_listing(self, request: ListingPreparationRequest) -> ListingProposal:
        payload = _read_json_object(self.listing_response_path, "listing response")
        result = parse_listing_fields_response(
            _restore_manual_candidate_images(payload, request), request
        )
        self.call_history.append(ListingLlmCallMetadata("FIELDS", "mock", "manual-json", "mock"))
        return result


class ManualChatListingLlmProvider(ListingLlmProvider):
    """Consume two in-memory developer Chat responses through normal contracts."""

    def __init__(self, category_response: dict, listing_response: dict):
        if not isinstance(category_response, dict) or not isinstance(listing_response, dict):
            raise ListingContractError("manual Chat responses must be JSON objects")
        self.category_response = deepcopy(category_response)
        self.listing_response = deepcopy(listing_response)
        self.call_history: list[ListingLlmCallMetadata] = []

    def resolve_category(self, request: CategoryResolutionRequest) -> CategoryResolution:
        del request
        result = parse_category_resolution(deepcopy(self.category_response))
        self.call_history.append(
            ListingLlmCallMetadata("CATEGORY", "manual-chat", "developer-selected", "mock")
        )
        return result

    def prepare_listing(self, request: ListingPreparationRequest) -> ListingProposal:
        payload = _restore_manual_candidate_images(deepcopy(self.listing_response), request)
        result = parse_listing_fields_response(payload, request)
        self.call_history.append(
            ListingLlmCallMetadata("FIELDS", "manual-chat", "developer-selected", "mock")
        )
        return result
