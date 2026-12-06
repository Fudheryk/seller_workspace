from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Mapping
from urllib.parse import urlparse

SUPPORTED_MARKETPLACES = frozenset({"EBAY_GB", "EBAY_FR", "EBAY_DE", "EBAY_US"})
ASPECT_MODES = frozenset({"FREE_TEXT", "SELECTION_ONLY"})
ASPECT_CARDINALITIES = frozenset({"SINGLE", "MULTI"})
DEFAULT_ASPECT_VALUE_MAX_LENGTH = 65


class ListingContractError(ValueError):
    """Raised when a JSON payload does not satisfy the listing contract."""


class SourceAlreadyCapturedError(ListingContractError):
    """Raised when this shop already owns a capture of the same source identity."""

    def __init__(self, product_draft_id: int):
        self.product_draft_id = int(product_draft_id)
        super().__init__(
            f"cette fiche a déjà été capturée (produit #{self.product_draft_id})"
        )


@dataclass(frozen=True)
class CanonicalProduct:
    source_type: str
    source_id: str
    source_url: str | None
    title: str
    description: str
    facts: dict[str, Any]
    images: tuple[str, ...]
    videos: tuple[str, ...] = ()


@dataclass(frozen=True)
class CategoryCandidate:
    category_id: str
    name: str
    path: tuple[str, ...]
    leaf: bool


@dataclass(frozen=True)
class RankedCategoryCandidate:
    """One locally retrieved leaf category with auditable ranking evidence."""

    category: CategoryCandidate
    score: float
    matched_terms: tuple[str, ...]


@dataclass(frozen=True)
class AspectDefinition:
    name: str
    required: bool
    mode: str
    cardinality: str
    allowed_values: tuple[str, ...]
    max_length: int = DEFAULT_ASPECT_VALUE_MAX_LENGTH
    usage: str = "OPTIONAL"
    data_type: str = "STRING"
    variation_specific: bool = False


@dataclass(frozen=True)
class DevelopmentListingInput:
    marketplace_id: str
    source: CanonicalProduct
    category_candidates: tuple[CategoryCandidate, ...]
    aspects_by_category: dict[str, tuple[AspectDefinition, ...]]


@dataclass(frozen=True)
class CategoryResolutionRequest:
    marketplace_id: str
    source: CanonicalProduct
    candidates: tuple[CategoryCandidate, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "marketplace_id": self.marketplace_id,
            "source": {
                "title": self.source.title,
                "description": self.source.description,
                "facts": self.source.facts,
            },
            "category_candidates": [
                {
                    "category_id": candidate.category_id,
                    "name": candidate.name,
                    "path": list(candidate.path),
                }
                for candidate in self.candidates
            ],
        }


@dataclass(frozen=True)
class CategoryResolution:
    selected_category_id: str
    reason: str
    evidence: str
    refined_query: str | None = None


@dataclass(frozen=True)
class ListingPreparationRequest:
    marketplace_id: str
    source: CanonicalProduct
    category: CategoryCandidate
    aspects: tuple[AspectDefinition, ...]
    description_template: str = "none"
    existing_listing: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        aspects = [
            asdict(aspect)
            | {
                "allowed_values": list(aspect.allowed_values),
                "max_length": aspect.max_length or DEFAULT_ASPECT_VALUE_MAX_LENGTH,
            }
            for aspect in self.aspects
        ]
        regenerating = bool(self.existing_listing)
        payload = {
            "marketplace_id": self.marketplace_id,
            "source": asdict(self.source) | {
                "images": list(self.source.images),
                "videos": list(self.source.videos),
            },
            "category": {
                "category_id": self.category.category_id,
                "name": self.category.name,
                "path": list(self.category.path),
            },
            "aspects": aspects,
            "required_aspect_names": [aspect.name for aspect in self.aspects if aspect.required],
            "candidate_images": list(self.source.images),
            "description_policy": {
                "llm_output": (
                    "sales_copy_with_image_slots"
                    if self.description_template not in {
                        "none",
                        "default_v1",
                        "",
                        "vevor_supplier_v1",
                        "amazon_homely_v1",
                    }
                    else "plain_factual_text_only"
                ),
                "template": self.description_template,
                "formatting_owner": "ebay_listing_engine",
                "html_or_markdown_allowed": False,
                "image_slot_tokens": ["{{IMAGE:n}}", "{{GALLERY}}"],
                "always_rewrite": regenerating,
            },
        }
        if regenerating:
            payload["existing_listing"] = dict(self.existing_listing)
            payload["purpose"] = "regenerate"
        return payload


@dataclass(frozen=True)
class AspectProposal:
    name: str
    value: str | None
    evidence: str | None


@dataclass(frozen=True)
class ListingProposal:
    title: str
    description: str
    aspects: tuple[AspectProposal, ...]
    images: tuple[str, ...]
    primary_image: str


@dataclass(frozen=True)
class PreparedListingDraft:
    marketplace_id: str
    source_id: str
    category: CategoryResolution
    proposal: ListingProposal
    status: str = "NEEDS_REVIEW"
    description_template: str = "none"

    def to_dict(self) -> dict[str, Any]:
        return {
            "marketplace_id": self.marketplace_id,
            "source_id": self.source_id,
            "status": self.status,
            "description_template": self.description_template,
            "category": asdict(self.category),
            "proposal": {
                "title": self.proposal.title,
                "description": self.proposal.description,
                "aspects": [asdict(aspect) for aspect in self.proposal.aspects],
                "images": list(self.proposal.images),
                "primary_image": self.proposal.primary_image,
            },
        }


def _mapping(value: object, field: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise ListingContractError(f"{field} must be an object")
    return value


def _strict_keys(value: Mapping[str, object], field: str, required: set[str], optional: set[str] | None = None) -> None:
    optional = optional or set()
    missing = sorted(required - set(value))
    extra = sorted(set(value) - required - optional)
    if missing:
        raise ListingContractError(f"{field} is missing: {', '.join(missing)}")
    if extra:
        raise ListingContractError(f"{field} has unsupported fields: {', '.join(extra)}")


def _string(value: object, field: str, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str) or (not allow_empty and not value.strip()):
        qualifier = "a string" if allow_empty else "a non-empty string"
        raise ListingContractError(f"{field} must be {qualifier}")
    return value.strip() if not allow_empty else value


def _optional_string(value: object, field: str) -> str | None:
    if value is None:
        return None
    if isinstance(value, str) and not value.strip():
        return None
    return _string(value, field)


def _boolean(value: object, field: str) -> bool:
    if not isinstance(value, bool):
        raise ListingContractError(f"{field} must be a boolean")
    return value


def _array(value: object, field: str, *, allow_empty: bool = True) -> list[object]:
    if not isinstance(value, list) or (not allow_empty and not value):
        qualifier = "an array" if allow_empty else "a non-empty array"
        raise ListingContractError(f"{field} must be {qualifier}")
    return value


def _url(value: object, field: str) -> str:
    url = _string(value, field)
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ListingContractError(f"{field} must be an absolute HTTPS URL")
    return url


def _unique(values: tuple[str, ...], field: str) -> None:
    if len(values) != len(set(values)):
        raise ListingContractError(f"{field} must not contain duplicates")


def parse_development_input(payload: Mapping[str, object]) -> DevelopmentListingInput:
    """Parse and type-check the developer-owned input JSON payload."""

    root = _mapping(payload, "payload")
    _strict_keys(
        root,
        "payload",
        {"marketplace_id", "source", "category_candidates", "aspects_by_category"},
    )
    marketplace_id = _string(root["marketplace_id"], "marketplace_id")
    if marketplace_id not in SUPPORTED_MARKETPLACES:
        raise ListingContractError(f"unsupported marketplace_id: {marketplace_id}")

    source_payload = _mapping(root["source"], "source")
    _strict_keys(
        source_payload,
        "source",
        {"source_type", "source_id", "title", "description", "facts", "images"},
        {"source_url", "videos"},
    )
    raw_images = _array(source_payload["images"], "source.images")
    images = tuple(_url(value, f"source.images[{index}]") for index, value in enumerate(raw_images))
    _unique(images, "source.images")
    raw_videos = _array(source_payload.get("videos", []), "source.videos")
    videos = tuple(_url(value, f"source.videos[{index}]") for index, value in enumerate(raw_videos))
    _unique(videos, "source.videos")
    facts = _mapping(source_payload["facts"], "source.facts")
    source_url_value = source_payload.get("source_url")
    source_url = _url(source_url_value, "source.source_url") if source_url_value is not None else None
    source = CanonicalProduct(
        source_type=_string(source_payload["source_type"], "source.source_type"),
        source_id=_string(source_payload["source_id"], "source.source_id"),
        source_url=source_url,
        title=_string(source_payload["title"], "source.title"),
        description=_string(source_payload["description"], "source.description", allow_empty=True),
        facts=dict(facts),
        images=images,
        videos=videos,
    )

    candidates = []
    for index, raw_candidate in enumerate(
        _array(root["category_candidates"], "category_candidates", allow_empty=False)
    ):
        field = f"category_candidates[{index}]"
        candidate_payload = _mapping(raw_candidate, field)
        _strict_keys(candidate_payload, field, {"category_id", "name", "path", "leaf"})
        path = tuple(
            _string(value, f"{field}.path[{path_index}]")
            for path_index, value in enumerate(_array(candidate_payload["path"], f"{field}.path", allow_empty=False))
        )
        candidates.append(
            CategoryCandidate(
                category_id=_string(candidate_payload["category_id"], f"{field}.category_id"),
                name=_string(candidate_payload["name"], f"{field}.name"),
                path=path,
                leaf=_boolean(candidate_payload["leaf"], f"{field}.leaf"),
            )
        )
    category_candidates = tuple(candidates)
    _unique(tuple(candidate.category_id for candidate in category_candidates), "category_candidates.category_id")

    raw_aspects_by_category = _mapping(root["aspects_by_category"], "aspects_by_category")
    aspects_by_category: dict[str, tuple[AspectDefinition, ...]] = {}
    for category_id, raw_aspects in raw_aspects_by_category.items():
        category_id = _string(category_id, "aspects_by_category key")
        definitions = []
        for index, raw_aspect in enumerate(_array(raw_aspects, f"aspects_by_category.{category_id}")):
            field = f"aspects_by_category.{category_id}[{index}]"
            aspect_payload = _mapping(raw_aspect, field)
            _strict_keys(
                aspect_payload,
                field,
                {"name", "required", "mode", "cardinality", "allowed_values"},
                {"max_length"},
            )
            mode = _string(aspect_payload["mode"], f"{field}.mode")
            if mode not in ASPECT_MODES:
                raise ListingContractError(f"{field}.mode is unsupported: {mode}")
            cardinality = _string(aspect_payload["cardinality"], f"{field}.cardinality")
            if cardinality not in ASPECT_CARDINALITIES:
                raise ListingContractError(f"{field}.cardinality is unsupported: {cardinality}")
            allowed_values = tuple(
                _string(value, f"{field}.allowed_values[{value_index}]")
                for value_index, value in enumerate(_array(aspect_payload["allowed_values"], f"{field}.allowed_values"))
            )
            _unique(allowed_values, f"{field}.allowed_values")
            max_length = aspect_payload.get("max_length")
            if max_length is None:
                max_length = DEFAULT_ASPECT_VALUE_MAX_LENGTH
            if (
                isinstance(max_length, bool) or not isinstance(max_length, int) or max_length <= 0
            ):
                raise ListingContractError(f"{field}.max_length must be a positive integer or null")
            definitions.append(
                AspectDefinition(
                    name=_string(aspect_payload["name"], f"{field}.name"),
                    required=_boolean(aspect_payload["required"], f"{field}.required"),
                    mode=mode,
                    cardinality=cardinality,
                    allowed_values=allowed_values,
                    max_length=max_length,
                )
            )
        typed_definitions = tuple(definitions)
        _unique(tuple(definition.name for definition in typed_definitions), f"aspects_by_category.{category_id}.name")
        aspects_by_category[category_id] = typed_definitions

    return DevelopmentListingInput(
        marketplace_id=marketplace_id,
        source=source,
        category_candidates=category_candidates,
        aspects_by_category=aspects_by_category,
    )


def parse_category_resolution(payload: Mapping[str, object]) -> CategoryResolution:
    """Parse the structured response returned by category resolution."""

    root = _mapping(payload, "category response")
    _strict_keys(
        root,
        "category response",
        {"selected_category_id", "reason", "evidence"},
        optional={"refined_query"},
    )
    refined_query = root.get("refined_query")
    if refined_query is not None:
        refined_query = _string(refined_query, "refined_query")
    return CategoryResolution(
        selected_category_id=_string(root["selected_category_id"], "selected_category_id"),
        reason=_string(root["reason"], "reason"),
        evidence=_string(root["evidence"], "evidence"),
        refined_query=refined_query,
    )


def parse_listing_proposal(payload: Mapping[str, object]) -> ListingProposal:
    """Parse the structured response returned by listing preparation."""

    root = _mapping(payload, "listing response")
    _strict_keys(root, "listing response", {"title", "description", "aspects", "images", "primary_image"})
    aspects = []
    for index, raw_aspect in enumerate(_array(root["aspects"], "aspects")):
        field = f"aspects[{index}]"
        aspect_payload = _mapping(raw_aspect, field)
        _strict_keys(aspect_payload, field, {"name", "value", "evidence"})
        aspects.append(
            AspectProposal(
                name=_string(aspect_payload["name"], f"{field}.name"),
                value=_optional_string(aspect_payload["value"], f"{field}.value"),
                evidence=_optional_string(aspect_payload["evidence"], f"{field}.evidence"),
            )
        )
    images = tuple(
        _url(value, f"images[{index}]")
        for index, value in enumerate(_array(root["images"], "images", allow_empty=False))
    )
    return ListingProposal(
        title=_string(root["title"], "title"),
        description=_string(root["description"], "description", allow_empty=True),
        aspects=tuple(aspects),
        images=images,
        primary_image=_url(root["primary_image"], "primary_image"),
    )


def parse_prepared_listing_draft(payload: Mapping[str, object]) -> PreparedListingDraft:
    """Parse one persisted review snapshot back into the typed domain model."""

    root = _mapping(payload, "listing draft")
    _strict_keys(
        root,
        "listing draft",
        {"marketplace_id", "source_id", "status", "category", "proposal"},
        {"description_template"},
    )
    marketplace_id = _string(root["marketplace_id"], "marketplace_id")
    if marketplace_id not in SUPPORTED_MARKETPLACES:
        raise ListingContractError(f"unsupported marketplace_id: {marketplace_id}")
    status = _string(root["status"], "status")
    if status != "NEEDS_REVIEW":
        raise ListingContractError("a review snapshot must have NEEDS_REVIEW status")
    template = root.get("description_template") or "none"
    if not isinstance(template, str):
        raise ListingContractError("description_template must be a string")
    return PreparedListingDraft(
        marketplace_id=marketplace_id,
        source_id=_string(root["source_id"], "source_id"),
        category=parse_category_resolution(_mapping(root["category"], "category")),
        proposal=parse_listing_proposal(_mapping(root["proposal"], "proposal")),
        status=status,
        description_template=template.strip() or "none",
    )
