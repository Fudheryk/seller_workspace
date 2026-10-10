from abc import ABC, abstractmethod
from dataclasses import dataclass

from projects.seller_workspace.services.ebay.listing.models import (
    CategoryResolution,
    CategoryResolutionRequest,
    ListingPreparationRequest,
    ListingProposal,
)


@dataclass(frozen=True)
class ListingLlmCallMetadata:
    step: str
    provider: str
    model: str
    mode: str
    response_id: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None


class ListingLlmProvider(ABC):
    """Provider-independent two-step LLM contract."""

    @abstractmethod
    def resolve_category(self, request: CategoryResolutionRequest) -> CategoryResolution:
        """Select one category from the candidates supplied in ``request``."""

    @abstractmethod
    def prepare_listing(self, request: ListingPreparationRequest) -> ListingProposal:
        """Return all eBay fields and an ordered subset of source image URLs."""
