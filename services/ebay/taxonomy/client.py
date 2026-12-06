from urllib.parse import quote
from pathlib import Path

from projects.seller_workspace.services.ebay.app_tokens import get_ebay_application_token
from projects.seller_workspace.services.ebay.client import EbayConfigurationError
from projects.seller_workspace.services.ebay.rest_client import EbayRestClient

TAXONOMY_API_PREFIX = "/commerce/taxonomy/v1"


class EbayTaxonomyClient:
    """Targeted Taxonomy reads; intentionally excludes full-tree download."""

    def __init__(self, rest_client: EbayRestClient | None = None):
        self.rest = rest_client or EbayRestClient(get_ebay_application_token)

    def get_default_tree(self, marketplace_id: str) -> dict:
        return self.rest.get_json(
            f"{TAXONOMY_API_PREFIX}/get_default_category_tree_id",
            params={"marketplace_id": _required(marketplace_id, "marketplace_id")},
        )

    def get_category_tree(self, category_tree_id: str) -> dict:
        return self.rest.get_json(
            f"{TAXONOMY_API_PREFIX}/category_tree/{_path(category_tree_id)}"
        )

    def fetch_item_aspects(self, category_tree_id: str) -> bytes:
        return self.rest.get_bytes(
            f"{TAXONOMY_API_PREFIX}/category_tree/{_path(category_tree_id)}/fetch_item_aspects"
        )

    def download_item_aspects(
        self,
        category_tree_id: str,
        destination: str | Path,
        *,
        read_timeout: float = 600.0,
    ) -> int:
        return self.rest.download(
            f"{TAXONOMY_API_PREFIX}/category_tree/{_path(category_tree_id)}/fetch_item_aspects",
            destination,
            read_timeout=read_timeout,
        )

    def get_category_suggestions(self, category_tree_id: str, query: str) -> dict:
        return self.rest.get_json(
            f"{TAXONOMY_API_PREFIX}/category_tree/{_path(category_tree_id)}/get_category_suggestions",
            params={"q": _required(query, "query")},
        )

    def get_category_subtree(self, category_tree_id: str, category_id: str) -> dict:
        return self.rest.get_json(
            f"{TAXONOMY_API_PREFIX}/category_tree/{_path(category_tree_id)}/get_category_subtree",
            params={"category_id": _required(category_id, "category_id")},
        )

    def get_category_aspects(self, category_tree_id: str, category_id: str) -> dict:
        return self.rest.get_json(
            f"{TAXONOMY_API_PREFIX}/category_tree/{_path(category_tree_id)}/get_item_aspects_for_category",
            params={"category_id": _required(category_id, "category_id")},
        )

    def get_expired_categories(self, category_tree_id: str, category_ids: tuple[str, ...]) -> dict:
        if not category_ids:
            raise EbayConfigurationError("category_ids must not be empty")
        return self.rest.get_json(
            f"{TAXONOMY_API_PREFIX}/category_tree/{_path(category_tree_id)}/get_expired_categories",
            params={"category_ids": ",".join(category_ids)},
        )


def _required(value: str, field: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise EbayConfigurationError(f"{field} must not be empty")
    return normalized


def _path(value: str) -> str:
    return quote(_required(value, "path identifier"), safe="")
