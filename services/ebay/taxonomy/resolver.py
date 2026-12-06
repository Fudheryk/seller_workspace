from __future__ import annotations

import re
import threading
import time
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Any, Callable, TypeVar

from projects.seller_workspace.services.ebay.listing.models import (
    ASPECT_CARDINALITIES,
    ASPECT_MODES,
    DEFAULT_ASPECT_VALUE_MAX_LENGTH,
    AspectDefinition,
    CategoryCandidate,
    RankedCategoryCandidate,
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

_LOCAL_SEARCH_STOPWORDS = frozenset({
    "vevor", "fur", "für", "und", "oder", "mit", "ohne", "von", "aus", "der", "die", "das",
    "des", "den", "dem", "ein", "eine", "einer", "pour", "avec", "sans", "les", "des", "une",
    "dans", "the", "and", "with", "without", "for", "from", "this", "that", "set", "kit", "neu",
    "new", "cm", "mm", "kg", "w", "v", "l", "m", "pcs", "stk", "stuck", "stück",
})
_LOCAL_SEARCH_GENERIC_LEAVES = frozenset({"sonstige", "weitere", "other", "others", "autres"})
_LOCAL_TERM_EXPANSIONS = {
    # Marketplace labels do not always reuse the supplier's product noun.
    # Keep this deliberately small and auditable; it only improves recall and
    # never authorizes a category by itself.
    "katzenhaus": (("betten", 30), ("mobel", 8)),
    "katzenhutte": (("betten", 30), ("mobel", 8)),
    "katzenheim": (("betten", 30), ("mobel", 8)),
    "katzenunterstand": (("betten", 30), ("mobel", 8)),
    # eBay DE has no dedicated wall-chaser leaf.  The closest powered-tool
    # leaf is filed under concrete saws, while a literal search otherwise
    # tends to surface the much broader hand-tool masonry category.
    "mauernutfrase": (("betonsagen", 55),),
    "mauernutfraser": (("betonsagen", 55),),
    "mauerschlitzer": (("betonsagen", 55),),
}


@dataclass(frozen=True)
class _LocalCategoryCorpus:
    categories: tuple[CategoryCandidate, ...]
    leaf_tokens: tuple[tuple[str, ...], ...]
    path_tokens: tuple[tuple[str, ...], ...]
    exact_index: dict[str, tuple[int, ...]]
    prefix_index: dict[str, tuple[int, ...]]
    document_frequency: dict[str, int]
    parent_index: dict[tuple[str, ...], tuple[int, ...]]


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
        self._local_corpora: dict[tuple[str, str], _LocalCategoryCorpus] = {}

    def get_local_category_candidates(
        self,
        marketplace_id: str,
        *,
        title: str,
        supplier_heading: str = "",
        description: str = "",
        aspect_values: tuple[str, ...] = (),
        current_category_id: str = "",
        limit: int = 20,
    ) -> tuple[RankedCategoryCandidate, ...]:
        """Rank leaves from the complete local tree without calling eBay.

        The score is retrieval evidence only.  The LLM still decides whether a
        candidate is demonstrably more precise than the current category.
        """

        if not 2 <= int(limit) <= 50:
            raise ListingContractError("local category candidate limit must be between 2 and 50")
        metadata = self.repository.get_tree_metadata(marketplace_id)
        if metadata is None or not self.repository.has_complete_tree(
            marketplace_id, metadata.category_tree_version
        ):
            raise ListingContractError(
                f"complete local Taxonomy tree is missing for {marketplace_id}"
            )
        corpus_key = (marketplace_id, metadata.category_tree_version)
        corpus = self._local_corpora.get(corpus_key)
        if corpus is None:
            with self._miss_lock:
                corpus = self._local_corpora.get(corpus_key)
                if corpus is None:
                    corpus = _build_local_category_corpus(
                        self.repository.list_leaf_categories(
                            marketplace_id, metadata.category_tree_version
                        )
                    )
                    self._local_corpora[corpus_key] = corpus

        weighted_terms: Counter[str] = Counter()
        for value, weight in (
            (title, 8),
            (supplier_heading, 7),
            (description, 2),
            # Existing aspects may be precisely what the audit must correct.
            # They are supporting evidence, never stronger than source copy.
            (" ".join(aspect_values), 1),
        ):
            for token in _local_search_tokens(value):
                weighted_terms[token] += weight
        for term in tuple(weighted_terms):
            for expansion, weight in _LOCAL_TERM_EXPANSIONS.get(term, ()):
                weighted_terms[expansion] = max(weighted_terms[expansion], weight)
        best_by_prefix: dict[str, tuple[int, str]] = {}
        for term, weight in weighted_terms.items():
            if len(term) < 5:
                continue
            previous = best_by_prefix.get(term[:5])
            if previous is None or weight > previous[0]:
                best_by_prefix[term[:5]] = (weight, term)

        pool: set[int] = set()
        for term in weighted_terms:
            pool.update(corpus.exact_index.get(term, ()))
            if len(term) >= 5:
                pool.update(corpus.prefix_index.get(term[:5], ()))

        current_index = next(
            (index for index, value in enumerate(corpus.categories)
             if value.category_id == current_category_id),
            None,
        )
        if current_index is not None:
            pool.add(current_index)
            current_parent = _normalized_category_parent(
                corpus.categories[current_index]
            )
            pool.update(corpus.parent_index.get(current_parent, ()))

        ranked: list[tuple[float, int, tuple[str, ...]]] = []
        corpus_size = max(1, len(corpus.categories))
        for index in pool:
            leaf = corpus.leaf_tokens[index]
            path = corpus.path_tokens[index]
            score = 0.0
            matched: set[str] = set()
            # One category word receives only its strongest evidence match.
            # Without this cap, Katzenhaus/Katzenheim/Katzenhütte would count
            # three times against every unrelated leaf beginning with Katzen-.
            contributions: dict[str, float] = {}
            for category_token, factor_exact, factor_prefix in (
                *((token, 5.0, 3.2) for token in leaf),
                *((token, 1.4, 0.8) for token in path),
            ):
                frequency = max(1, corpus.document_frequency.get(category_token, 1))
                rarity = 1.0 + min(4.0, corpus_size / frequency / 1000.0)
                exact_weight = weighted_terms.get(category_token)
                exact = (
                    (exact_weight * factor_exact * rarity, category_token)
                    if exact_weight is not None else None
                )
                prefix_match = (
                    best_by_prefix.get(category_token[:5])
                    if len(category_token) >= 5 else None
                )
                # Treat a short singular/plural suffix as the same lexical
                # evidence (Heissluftpistole/Heissluftpistolen, for example),
                # rather than as the much weaker five-character prefix hit.
                inflection_match = None
                if prefix_match is not None:
                    source_term = prefix_match[1]
                    if (
                        min(len(category_token), len(source_term)) >= 7
                        and abs(len(category_token) - len(source_term)) <= 3
                        and (
                            category_token.startswith(source_term)
                            or source_term.startswith(category_token)
                        )
                    ):
                        inflection_match = (
                            prefix_match[0] * factor_exact * rarity,
                            source_term,
                        )
                prefix = (
                    (prefix_match[0] * factor_prefix * rarity, prefix_match[1])
                    if prefix_match is not None else None
                )
                best = max(
                    (value for value in (exact, inflection_match, prefix) if value is not None),
                    default=None,
                )
                if best is not None:
                    contributions[best[1]] = max(contributions.get(best[1], 0.0), best[0])
                    matched.add(best[1])
            score += sum(contributions.values())
            normalized_leaf = " ".join(leaf)
            normalized_title = " ".join(_local_search_tokens(title))
            normalized_heading = " ".join(_local_search_tokens(supplier_heading))
            if normalized_leaf and normalized_leaf in normalized_title:
                score += 80.0
            if normalized_leaf and normalized_leaf in normalized_heading:
                score += 70.0
            if any(token in _LOCAL_SEARCH_GENERIC_LEAVES for token in leaf):
                score -= 25.0
            ranked.append((score, index, tuple(sorted(matched))))

        ranked.sort(key=lambda value: (-value[0], corpus.categories[value[1]].category_id))

        # Preserve retrieval diversity while ensuring the strongest coherent
        # taxonomy branch is represented.  This makes semantic neighbours such
        # as Katzen > Betten visible even when the source says Katzenhaus and
        # the leaf label shares no literal word with it.
        branches: dict[tuple[str, ...], list[tuple[float, int, tuple[str, ...]]]] = defaultdict(list)
        for value in ranked:
            normalized_path = _normalized_category_parent(corpus.categories[value[1]])
            if normalized_path:
                branches[normalized_path].append(value)
        best_branch = max(
            branches.values(),
            key=lambda values: (sum(max(0.0, value[0]) for value in values), len(values)),
            default=[],
        )
        selected_by_index: dict[int, tuple[float, int, tuple[str, ...]]] = {}
        for value in ranked[: max(8, int(limit) // 3)]:
            selected_by_index[value[1]] = value
        current_branch: list[tuple[float, int, tuple[str, ...]]] = []
        if current_index is not None:
            current_key = _normalized_category_parent(corpus.categories[current_index])
            current_branch = branches.get(current_key, [])
            for value in current_branch[:4]:
                selected_by_index[value[1]] = value
        for value in best_branch:
            if len(selected_by_index) >= int(limit):
                break
            selected_by_index[value[1]] = value
        for value in ranked:
            if len(selected_by_index) >= int(limit):
                break
            selected_by_index[value[1]] = value
        selected = sorted(
            selected_by_index.values(),
            key=lambda value: (-value[0], corpus.categories[value[1]].category_id),
        )
        if current_index is not None and all(index != current_index for _, index, _ in selected):
            current_match = next(value for value in ranked if value[1] == current_index)
            selected = [*selected[: int(limit) - 1], current_match]
        best_branch_indexes = {value[1] for value in best_branch}
        current_branch_indexes = {value[1] for value in current_branch}
        current_score = next(
            (value[0] for value in ranked if value[1] == current_index), 0.0
        )
        best_branch_score = max((value[0] for value in best_branch), default=0.0)
        prioritize_best_branch = (
            len(best_branch_indexes) >= 5
            and current_score < 50.0
            and best_branch_score > max(20.0, current_score * 1.35)
        )
        selected.sort(key=lambda value: (
            0 if value[1] == current_index else (
                1 if prioritize_best_branch and value[1] in best_branch_indexes else (
                    2 if value[1] in current_branch_indexes else 3
                )
            ),
            -value[0],
            corpus.categories[value[1]].category_id,
        ))
        return tuple(
            RankedCategoryCandidate(corpus.categories[index], round(score, 2), matched)
            for score, index, matched in selected
        )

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


def _local_search_tokens(value: str) -> tuple[str, ...]:
    normalized = unicodedata.normalize("NFKD", str(value or "")).casefold()
    normalized = "".join(character for character in normalized if not unicodedata.combining(character))
    normalized = normalized.replace("ß", "ss")
    tokens = []
    for token in re.findall(r"[a-z0-9]+", normalized):
        if (
            len(token) < 2
            or token in _LOCAL_SEARCH_STOPWORDS
            or token.isdigit()
        ):
            continue
        tokens.append(token)
    return tuple(dict.fromkeys(tokens))


def _build_local_category_corpus(
    categories: tuple[CategoryCandidate, ...],
) -> _LocalCategoryCorpus:
    exact: dict[str, list[int]] = defaultdict(list)
    prefixes: dict[str, list[int]] = defaultdict(list)
    document_frequency: Counter[str] = Counter()
    leaf_tokens: list[tuple[str, ...]] = []
    path_tokens: list[tuple[str, ...]] = []
    parents: dict[tuple[str, ...], list[int]] = defaultdict(list)
    for index, category in enumerate(categories):
        leaf = _local_search_tokens(category.name)
        path = _local_search_tokens(" ".join(category.path[:-1]))
        leaf_tokens.append(leaf)
        path_tokens.append(path)
        parents[_normalized_category_parent(category)].append(index)
        all_tokens = set((*leaf, *path))
        for token in all_tokens:
            exact[token].append(index)
            document_frequency[token] += 1
            if len(token) >= 5:
                prefixes[token[:5]].append(index)
    return _LocalCategoryCorpus(
        categories=categories,
        leaf_tokens=tuple(leaf_tokens),
        path_tokens=tuple(path_tokens),
        exact_index={key: tuple(value) for key, value in exact.items()},
        prefix_index={key: tuple(dict.fromkeys(value)) for key, value in prefixes.items()},
        document_frequency=dict(document_frequency),
        parent_index={key: tuple(value) for key, value in parents.items()},
    )


def _normalized_category_parent(category: CategoryCandidate) -> tuple[str, ...]:
    return tuple(
        normalized
        for raw_segment in category.path[:-1]
        for normalized in (" ".join(_local_search_tokens(raw_segment)),)
        if normalized and normalized != "root"
    )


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
