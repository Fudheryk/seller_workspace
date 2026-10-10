from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from projects.seller_workspace.services.ebay.listing.models import CanonicalProduct


@dataclass(frozen=True)
class AdaptedSource:
    """Immutable source evidence and its provider-independent product."""

    raw_payload: dict[str, Any]
    canonical_product: CanonicalProduct


class SourceAdapter(Protocol):
    """Contract implemented by every explicitly enabled supplier adapter."""

    provider_id: str

    def adapt_response(self, response: object, source_url: str) -> AdaptedSource:
        """Validate and convert one captured supplier response."""
