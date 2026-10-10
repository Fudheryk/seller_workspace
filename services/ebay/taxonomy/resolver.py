from __future__ import annotations

import re
import threading
import time
import unicodedata
from typing import Any, Callable, TypeVar

from projects.seller_workspace.services.ebay.listing.models import (
    ASPECT_CARDINALITIES,
    ASPECT_MODES,
    DEFAULT_ASPECT_VALUE_MAX_LENGTH,
    AspectDefinition,
    CategoryCandidate,
    ListingContractError,
)
from projects.seller_workspace.services.ebay.taxonomy.client import EbayTaxonomyClient
from projects.seller_workspace.services.ebay.taxonomy.repository import (
    CategoryTreeMetadata,
    TaxonomyAspectRecord,
    TaxonomyCategoryRecord,
    TaxonomyRepository,
)

TREE_METADATA_TTL_SECONDS = 24 * 60 * 60
POSITIVE_QUERY_TTL_SECONDS = 30 * 24 * 60 * 60
NEGATIVE_QUERY_TTL_SECONDS = 6 * 60 * 60
VALIDATED_CATEGORY_MAPPING_MIN_COUNT = 2
ResultT = TypeVar("ResultT")


class LazyTaxonomyResolver:
    """Resolve leaf candidates locally and call eBay only for missing cache entries."""

    def __init__(
        self,
        repository: TaxonomyRepository,
        client: EbayTaxonomyClient,
        *,
        clock: Callable[[], float] = time.time,
    ):
        self.repository = repository
        self.client = client
        self.clock = clock
        self._miss_lock = threading.RLock()

    def get_category_candidates(
        self,
        marketplace_id: str,
        query: str,
    ) -> tuple[CategoryCandidate, ...]:
        normalized_query = normalize_taxonomy_query(query)
        metadata = self._get_current_tree_metadata(marketplace_id)
        cached = self._get_cached_query(marketplace_id, normalized_query, metadata)
        if cached is not None:
            return cached
        with self._miss_lock:
            metadata = self._get_current_tree_metadata(marketplace_id)
            cached = self._get_cached_query(marketplace_id, normalized_query, metadata)
            if cached is not None:
                return cached
            self._record_api_call(marketplace_id, "category_suggestions")
            payload = self.client.get_category_suggestions(
                metadata.category_tree_id,
                normalized_query,
            )
            tree_version = _required_string(payload, "categoryTreeVersion")
            if tree_version != metadata.category_tree_version:
                metadata = CategoryTreeMetadata(
                    marketplace_id,
                    _required_string(payload, "categoryTreeId"),
                    tree_version,
                    int(self.clock()),
                )
                self.repository.save_tree_metadata(metadata)
            categories, result_category_ids = _parse_suggestions(payload)
            self.repository.save_query_and_categories(
                marketplace_id,
                normalized_query,
                metadata.category_tree_version,
                categories,
                result_category_ids,
                int(self.clock()),
            )
            return self.repository.get_categories(
                marketplace_id,
                metadata.category_tree_version,
                result_category_ids,
            )

    def get_validated_category_mapping(
        self,
        source_type: str,
        source_product_type: str,
        marketplace_id: str,
    ) -> CategoryCandidate | None:
        """Return a current, repeatedly human-validated mapping without suggestions."""

        normalized_source_type = source_type.strip().casefold()
        normalized_product_type = normalize_taxonomy_query(source_product_type)
        if not normalized_source_type or not normalized_product_type:
            return None
        metadata = self._get_current_tree_metadata(marketplace_id)
        mapping = self.repository.get_category_mapping(
            normalized_source_type,
            normalized_product_type,
            marketplace_id,
        )
        if (
            mapping is None
            or mapping.validated_count < VALIDATED_CATEGORY_MAPPING_MIN_COUNT
            or mapping.category_tree_version != metadata.category_tree_version
        ):
            return None
        return self.confirm_category_leaf(marketplace_id, mapping.category_id)

    def confirm_category_leaf(
        self,
        marketplace_id: str,
        category_id: str,
    ) -> CategoryCandidate:
        """Confirm a leaf locally, using one subtree call only when it is unknown."""

        normalized_category_id = category_id.strip()
        if not normalized_category_id:
            raise ListingContractError("category_id must not be empty")
        metadata = self._get_current_tree_metadata(marketplace_id)
        cached = self.repository.get_category(
            marketplace_id,
            metadata.category_tree_version,
            normalized_category_id,
        )
        if cached is not None and cached.leaf:
            return cached
        with self._miss_lock:
            cached = self.repository.get_category(
                marketplace_id,
                metadata.category_tree_version,
                normalized_category_id,
            )
            if cached is not None and cached.leaf:
                return cached
            self._record_api_call(marketplace_id, "category_subtree")
            payload = self.client.get_category_subtree(
                metadata.category_tree_id,
                normalized_category_id,
            )
            tree_version = _required_string(payload, "categoryTreeVersion")
            if tree_version != metadata.category_tree_version:
                metadata = CategoryTreeMetadata(
                    marketplace_id,
                    _required_string(payload, "categoryTreeId"),
                    tree_version,
                    int(self.clock()),
                )
                self.repository.save_tree_metadata(metadata)
            records = _parse_subtree(payload)
            self.repository.save_categories(
                marketplace_id,
                metadata.category_tree_version,
                records,
                int(self.clock()),
            )
            confirmed = self.repository.get_category(
                marketplace_id,
                metadata.category_tree_version,
                normalized_category_id,
            )
            if confirmed is None or not confirmed.leaf:
                raise ListingContractError(f"eBay category {normalized_category_id} is not a confirmed leaf")
            return confirmed

    def invalidate_expired_categories(
        self,
        marketplace_id: str,
        category_ids: tuple[str, ...],
    ) -> tuple[str, ...]:
        """Ask eBay about selected IDs and evict only the expired cache entries."""

        normalized_ids = tuple(dict.fromkeys(category_id.strip() for category_id in category_ids))
        if not normalized_ids or any(not category_id for category_id in normalized_ids):
            raise ListingContractError("category_ids must contain at least one non-empty identifier")
        metadata = self._get_current_tree_metadata(marketplace_id)
        self._record_api_call(marketplace_id, "expired_categories")
        payload = self.client.get_expired_categories(metadata.category_tree_id, normalized_ids)
        response_tree_id = _required_string(payload, "categoryTreeId")
        response_tree_version = _required_string(payload, "categoryTreeVersion")
        if response_tree_id != metadata.category_tree_id:
            raise ListingContractError("eBay expired categories response uses an unexpected category tree")
        expired_ids = _parse_expired_category_ids(payload, normalized_ids)

        # A version change already isolates the former cache. Saving it here
        # also prevents the next operation from repeating the daily tree call.
        if response_tree_version != metadata.category_tree_version:
            metadata = CategoryTreeMetadata(
                marketplace_id,
                response_tree_id,
                response_tree_version,
                int(self.clock()),
            )
            self.repository.save_tree_metadata(metadata)
        self.repository.invalidate_categories(
            marketplace_id,
            metadata.category_tree_version,
            expired_ids,
        )
        return expired_ids

    def get_or_refresh_category_aspects(
        self,
        marketplace_id: str,
        category_id: str,
    ) -> tuple[AspectDefinition, ...]:
        """Return the cache for the current tree version, fetching on a miss."""

        confirmed = self.confirm_category_leaf(marketplace_id, category_id)
        metadata = self._get_current_tree_metadata(marketplace_id)
        cached = self.repository.get_category_aspects(
            marketplace_id,
            metadata.category_tree_version,
            confirmed.category_id,
        )
        if cached is not None:
            return cached.definitions
        with self._miss_lock:
            cached = self.repository.get_category_aspects(
                marketplace_id,
                metadata.category_tree_version,
                confirmed.category_id,
            )
            if cached is not None:
                return cached.definitions
            self._record_api_call(marketplace_id, "category_aspects")
            payload = self.client.get_category_aspects(
                metadata.category_tree_id,
                confirmed.category_id,
            )
            aspects = _parse_category_aspects(payload)
            self.repository.replace_category_aspects(
                marketplace_id,
                metadata.category_tree_version,
                confirmed.category_id,
                aspects,
                int(self.clock()),
            )
            return tuple(aspect.definition for aspect in aspects)

    def run_with_category_aspects_retry(
        self,
        marketplace_id: str,
        category_id: str,
        operation: Callable[[tuple[AspectDefinition, ...]], ResultT],
        *,
        is_metadata_error: Callable[[Exception], bool],
    ) -> ResultT:
        """Run an operation and refresh aspects before one metadata-only retry."""

        aspects = self.get_or_refresh_category_aspects(marketplace_id, category_id)
        try:
            return operation(aspects)
        except Exception as exc:
            if not is_metadata_error(exc):
                raise
        metadata = self._get_current_tree_metadata(marketplace_id)
        self.repository.invalidate_category_aspects(
            marketplace_id,
            metadata.category_tree_version,
            category_id.strip(),
        )
        refreshed_aspects = self.get_or_refresh_category_aspects(marketplace_id, category_id)
        return operation(refreshed_aspects)

    def _get_current_tree_metadata(self, marketplace_id: str) -> CategoryTreeMetadata:
        now = int(self.clock())
        cached = self.repository.get_tree_metadata(marketplace_id)
        if cached and cached.checked_at + TREE_METADATA_TTL_SECONDS > now:
            return cached
        with self._miss_lock:
            cached = self.repository.get_tree_metadata(marketplace_id)
            if cached and cached.checked_at + TREE_METADATA_TTL_SECONDS > now:
                return cached
            self._record_api_call(marketplace_id, "default_tree")
            payload = self.client.get_default_tree(marketplace_id)
            metadata = CategoryTreeMetadata(
                marketplace_id=marketplace_id,
                category_tree_id=_required_string(payload, "categoryTreeId"),
                category_tree_version=_required_string(payload, "categoryTreeVersion"),
                checked_at=now,
            )
            self.repository.save_tree_metadata(metadata)
            return metadata

    def _record_api_call(self, marketplace_id: str, operation: str) -> None:
        self.repository.record_api_call(marketplace_id, operation, int(self.clock()))

    def _get_cached_query(
        self,
        marketplace_id: str,
        normalized_query: str,
        metadata: CategoryTreeMetadata,
    ) -> tuple[CategoryCandidate, ...] | None:
        cached = self.repository.get_query(
            marketplace_id,
            normalized_query,
            metadata.category_tree_version,
        )
        if cached is None:
            return None
        ttl = POSITIVE_QUERY_TTL_SECONDS if cached.result_count else NEGATIVE_QUERY_TTL_SECONDS
        if cached.fetched_at + ttl <= int(self.clock()):
            return None
        categories = self.repository.get_categories(
            marketplace_id,
            metadata.category_tree_version,
            cached.category_ids,
        )
        if len(categories) != cached.result_count:
            return None
        return categories


def normalize_taxonomy_query(query: str) -> str:
    value = unicodedata.normalize("NFKC", query).strip().casefold()
    value = re.sub(r"\s+", " ", value)
    if len(value) < 2:
        raise ListingContractError("Taxonomy query must contain at least two characters")
    return value


def _parse_suggestions(
    payload: dict[str, Any],
) -> tuple[tuple[TaxonomyCategoryRecord, ...], tuple[str, ...]]:
    raw_suggestions = payload.get("categorySuggestions", [])
    if not isinstance(raw_suggestions, list):
        raise ListingContractError("eBay categorySuggestions must be an array")
    records: dict[str, TaxonomyCategoryRecord] = {}
    result_ids = []
    for raw_suggestion in raw_suggestions:
        if not isinstance(raw_suggestion, dict):
            continue
        raw_category = raw_suggestion.get("category")
        if not isinstance(raw_category, dict):
            continue
        category_id = _required_string(raw_category, "categoryId")
        if category_id in result_ids:
            continue
        ancestors = raw_suggestion.get("categoryTreeNodeAncestors", [])
        if not isinstance(ancestors, list):
            raise ListingContractError("eBay categoryTreeNodeAncestors must be an array")
        ordered_ancestors = [ancestor for ancestor in reversed(ancestors) if isinstance(ancestor, dict)]
        ancestor_names = []
        parent_id = None
        for level, ancestor in enumerate(ordered_ancestors, start=1):
            ancestor_id = _required_string(ancestor, "categoryId")
            ancestor_name = _required_string(ancestor, "categoryName")
            ancestor_names.append(ancestor_name)
            records[ancestor_id] = TaxonomyCategoryRecord(
                category_id=ancestor_id,
                parent_category_id=parent_id,
                name=ancestor_name,
                path=tuple(ancestor_names),
                level=level,
                leaf=False,
            )
            parent_id = ancestor_id
        name = _required_string(raw_category, "categoryName")
        records[category_id] = TaxonomyCategoryRecord(
            category_id=category_id,
            parent_category_id=parent_id,
            name=name,
            path=tuple(ancestor_names + [name]),
            level=len(ancestor_names) + 1,
            leaf=True,
        )
        result_ids.append(category_id)
    return tuple(records.values()), tuple(result_ids)


def _required_string(payload: dict[str, Any], field: str) -> str:
    value = payload.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ListingContractError(f"eBay Taxonomy response is missing {field}")
    return value.strip()


def _parse_subtree(payload: dict[str, Any]) -> tuple[TaxonomyCategoryRecord, ...]:
    root = payload.get("categorySubtreeNode")
    if not isinstance(root, dict):
        raise ListingContractError("eBay Taxonomy subtree is missing categorySubtreeNode")
    records = []

    def visit(node: dict[str, Any], parent_id: str | None, path: tuple[str, ...]) -> None:
        raw_category = node.get("category")
        if not isinstance(raw_category, dict):
            raise ListingContractError("eBay Taxonomy subtree node is missing category")
        category_id = _required_string(raw_category, "categoryId")
        name = _required_string(raw_category, "categoryName")
        current_path = path + (name,)
        children = node.get("childCategoryTreeNodes", [])
        if not isinstance(children, list):
            raise ListingContractError("eBay childCategoryTreeNodes must be an array")
        leaf = node.get("leafCategoryTreeNode") is True
        records.append(
            TaxonomyCategoryRecord(
                category_id=category_id,
                parent_category_id=parent_id,
                name=name,
                path=current_path,
                level=int(node.get("categoryTreeNodeLevel", len(current_path))),
                leaf=leaf,
            )
        )
        for child in children:
            if isinstance(child, dict):
                visit(child, category_id, current_path)

    visit(root, None, ())
    return tuple(records)


def _parse_expired_category_ids(
    payload: dict[str, Any],
    requested_ids: tuple[str, ...],
) -> tuple[str, ...]:
    raw_ids = payload.get("expiredCategoryIds")
    if not isinstance(raw_ids, list) or any(not isinstance(value, str) or not value.strip() for value in raw_ids):
        raise ListingContractError("eBay expiredCategoryIds must be an array of non-empty strings")
    expired_ids = tuple(dict.fromkeys(value.strip() for value in raw_ids))
    unexpected = set(expired_ids).difference(requested_ids)
    if unexpected:
        raise ListingContractError("eBay returned an expired category that was not requested")
    return expired_ids


def _parse_category_aspects(payload: dict[str, Any]) -> tuple[TaxonomyAspectRecord, ...]:
    raw_aspects = payload.get("aspects")
    if not isinstance(raw_aspects, list):
        raise ListingContractError("eBay aspects must be an array")
    aspects = []
    names = set()
    for raw_aspect in raw_aspects:
        if not isinstance(raw_aspect, dict):
            raise ListingContractError("each eBay aspect must be an object")
        name = _required_string(raw_aspect, "localizedAspectName")
        if name in names:
            raise ListingContractError(f"eBay aspect is duplicated: {name}")
        names.add(name)
        constraint = raw_aspect.get("aspectConstraint")
        if not isinstance(constraint, dict):
            raise ListingContractError(f"eBay aspect {name} is missing aspectConstraint")
        mode = _required_string(constraint, "aspectMode")
        if mode not in ASPECT_MODES:
            raise ListingContractError(f"eBay aspect {name} has unsupported mode: {mode}")
        cardinality = _required_string(constraint, "itemToAspectCardinality")
        if cardinality not in ASPECT_CARDINALITIES:
            raise ListingContractError(f"eBay aspect {name} has unsupported cardinality: {cardinality}")
        required = constraint.get("aspectRequired", False)
        variation_specific = constraint.get("aspectEnabledForVariations", False)
        if not isinstance(required, bool) or not isinstance(variation_specific, bool):
            raise ListingContractError(f"eBay aspect {name} has invalid boolean constraints")
        max_length = constraint.get("aspectMaxLength")
        if max_length is None:
            max_length = DEFAULT_ASPECT_VALUE_MAX_LENGTH
        if (
            isinstance(max_length, bool) or not isinstance(max_length, int) or max_length <= 0
        ):
            raise ListingContractError(f"eBay aspect {name} has invalid aspectMaxLength")
        raw_values = raw_aspect.get("aspectValues", [])
        if not isinstance(raw_values, list):
            raise ListingContractError(f"eBay aspect {name} values must be an array")
        allowed_values = []
        if mode == "SELECTION_ONLY":
            for raw_value in raw_values:
                if not isinstance(raw_value, dict):
                    raise ListingContractError(f"eBay aspect {name} value must be an object")
                localized_value = _required_string(raw_value, "localizedValue")
                # Some live Taxonomy categories repeat the same localized
                # value with different metadata. Preserve first-seen order.
                if localized_value not in allowed_values:
                    allowed_values.append(localized_value)
        aspects.append(
            TaxonomyAspectRecord(
                definition=AspectDefinition(
                    name,
                    required,
                    mode,
                    cardinality,
                    tuple(allowed_values),
                    max_length,
                    usage=str(constraint.get("aspectUsage") or ("REQUIRED" if required else "OPTIONAL")),
                    data_type=str(constraint.get("aspectDataType") or "STRING"),
                    variation_specific=variation_specific,
                ),
                usage=str(constraint.get("aspectUsage") or ""),
                data_type=str(constraint.get("aspectDataType") or ""),
                variation_specific=variation_specific,
            )
        )
    return tuple(aspects)
