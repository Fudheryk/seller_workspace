from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing.source_adapters.base import AdaptedSource, SourceAdapter

CONFIG_PATH = Path(__file__).resolve().parent.parent / "source_providers.json"


@dataclass(frozen=True)
class AllowedSourceProvider:
    provider_id: str
    label: str
    host_suffixes: tuple[str, ...]


class AmazonSourceAdapter:
    provider_id = "amazon"

    def adapt_response(self, response: object, source_url: str) -> AdaptedSource:
        from projects.seller_workspace.services.ebay.listing.amazon_source import adapt_amazon_response

        return adapt_amazon_response(response, source_url)


class VevorSourceAdapter:
    provider_id = "vevor"

    def adapt_response(self, response: object, source_url: str) -> AdaptedSource:
        from projects.seller_workspace.services.ebay.listing.vevor_source import adapt_vevor_response

        return adapt_vevor_response(response, source_url)


class AliExpressSourceAdapter:
    provider_id = "aliexpress"

    def adapt_response(self, response: object, source_url: str) -> AdaptedSource:
        from projects.seller_workspace.services.ebay.listing.aliexpress_source import adapt_aliexpress_response

        return adapt_aliexpress_response(response, source_url)


_ADAPTERS: dict[str, SourceAdapter] = {
    "amazon": AmazonSourceAdapter(),
    "vevor": VevorSourceAdapter(),
    "aliexpress": AliExpressSourceAdapter(),
}


def allowed_source_providers() -> tuple[AllowedSourceProvider, ...]:
    """Load the explicit server-side whitelist and validate its adapters."""

    try:
        payload = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        raw_providers = payload["providers"]
    except (OSError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise ListingContractError("source provider whitelist is invalid") from exc
    if not isinstance(raw_providers, list) or not raw_providers:
        raise ListingContractError("source provider whitelist must contain providers")
    providers = []
    seen_ids: set[str] = set()
    seen_hosts: set[str] = set()
    for raw in raw_providers:
        if not isinstance(raw, dict):
            raise ListingContractError("source provider whitelist entries must be objects")
        provider_id = str(raw.get("id") or "").strip().lower()
        label = str(raw.get("label") or "").strip()
        raw_hosts = raw.get("host_suffixes")
        if provider_id not in _ADAPTERS:
            raise ListingContractError(f"whitelisted source provider has no adapter: {provider_id}")
        if not label or not isinstance(raw_hosts, list) or not raw_hosts:
            raise ListingContractError(f"source provider whitelist entry is incomplete: {provider_id}")
        hosts = tuple(str(host).strip().lower().strip(".") for host in raw_hosts)
        if any(not host or "/" in host or ":" in host for host in hosts):
            raise ListingContractError(f"source provider has an invalid host suffix: {provider_id}")
        if provider_id in seen_ids or seen_hosts.intersection(hosts):
            raise ListingContractError("source provider whitelist contains duplicate IDs or hosts")
        seen_ids.add(provider_id)
        seen_hosts.update(hosts)
        providers.append(AllowedSourceProvider(provider_id, label, hosts))
    return tuple(providers)


def resolve_source_adapter(source_url: str) -> tuple[AllowedSourceProvider, SourceAdapter]:
    """Resolve an HTTPS source URL through the allowlist; unknown means denied."""

    parsed = urlsplit(source_url.strip())
    hostname = (parsed.hostname or "").lower().rstrip(".")
    if parsed.scheme != "https" or not hostname or parsed.username or parsed.password:
        raise ListingContractError("source URL must be an absolute HTTPS URL")
    for provider in allowed_source_providers():
        if any(hostname == suffix or hostname.endswith(f".{suffix}") for suffix in provider.host_suffixes):
            return provider, _ADAPTERS[provider.provider_id]
    raise ListingContractError(f"source domain is not allowed: {hostname or 'missing host'}")


def adapt_source_response(response: object, source_url: str) -> AdaptedSource:
    provider, adapter = resolve_source_adapter(source_url)
    adapted = adapter.adapt_response(response, source_url)
    if adapted.canonical_product.source_type != provider.provider_id:
        raise ListingContractError("source adapter returned an inconsistent provider type")
    return adapted
