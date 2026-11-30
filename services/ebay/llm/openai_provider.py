from __future__ import annotations

import json
from dataclasses import asdict, replace
from typing import Any

import requests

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
from projects.seller_workspace.services.ebay.llm.prompt_contracts import (
    ListingPromptContract,
    category_prompt_contract,
    listing_fields_prompt_contract,
    render_fields_correction_prompt,
)

DEFAULT_RESPONSES_URL = "https://api.openai.com/v1/responses"


class _RetryableStructuredOutputError(ListingContractError):
    """A successful API response whose fields payload cannot satisfy the contract."""


class OpenAiListingLlmProvider(ListingLlmProvider):
    """Stateless Responses API provider using strict Structured Outputs."""

    def __init__(
        self,
        api_key: str,
        category_model: str,
        fields_model: str,
        fallback_model: str | None = None,
        timeout_seconds: float = 30.0,
        session=None,
        responses_url: str = DEFAULT_RESPONSES_URL,
    ):
        if not api_key.strip():
            raise ListingContractError("OPENAI_API_KEY is required when EBAY_LISTING_LLM_MODE=api")
        if not category_model.strip() or not fields_model.strip():
            raise ListingContractError("category and fields model names are required")
        if timeout_seconds <= 0:
            raise ListingContractError("LLM timeout must be greater than zero")
        self.api_key = api_key
        self.category_model = category_model
        self.fields_model = fields_model
        self.fallback_model = fallback_model
        self.timeout_seconds = timeout_seconds
        self.session = session or requests.Session()
        self.responses_url = responses_url
        self.call_history: list[ListingLlmCallMetadata] = []

    def resolve_category(self, request: CategoryResolutionRequest) -> CategoryResolution:
        payload = self._request_json(
            contract=category_prompt_contract(request),
            model=self.category_model,
        )
        return parse_category_resolution(payload)

    def prepare_listing(self, request: ListingPreparationRequest) -> ListingProposal:
        contract = listing_fields_prompt_contract(request)
        try:
            payload = self._request_json(contract=contract, model=self.fields_model)
        except _RetryableStructuredOutputError:
            if not self.fallback_model or self.fallback_model == self.fields_model:
                raise
        else:
            try:
                return parse_listing_fields_response(payload, request)
            except ListingContractError:
                # The HTTP response and JSON decoding succeeded; only the typed
                # fields contract failed, which is eligible for one retry.
                if not self.fallback_model or self.fallback_model == self.fields_model:
                    raise

        fallback_payload = self._request_json(contract=contract, model=self.fallback_model)
        return parse_listing_fields_response(fallback_payload, request)

    def retry_prepare_listing(
        self,
        request: ListingPreparationRequest,
        previous: ListingProposal,
        issues,
    ) -> ListingProposal:
        """Re-run FIELDS with the validator issues and the previous JSON."""

        contract = listing_fields_prompt_contract(request)
        previous_json = {
            "title": previous.title,
            "description": previous.description,
            "aspects": [asdict(item) for item in previous.aspects],
            "images": list(previous.images),
            "primary_image": previous.primary_image,
        }
        issue_payload = [
            {"code": issue.code, "field": issue.field, "message": issue.message}
            for issue in issues
        ]
        patched = replace(
            contract,
            instructions=(
                f"{contract.instructions.rstrip()}\n\n"
                f"{render_fields_correction_prompt(previous_json, issue_payload)}"
            ),
        )
        payload = self._request_json(contract=patched, model=self.fields_model)
        return parse_listing_fields_response(payload, request)

    def _request_json(
        self,
        *,
        contract: ListingPromptContract,
        model: str,
    ) -> dict[str, Any]:
        request_payload = {
            "model": model,
            "instructions": contract.instructions,
            "input": json.dumps(
                contract.input_payload,
                ensure_ascii=False,
                separators=(",", ":"),
                sort_keys=True,
            ),
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": contract.schema_name,
                    "strict": True,
                    "schema": contract.response_schema,
                }
            },
            "store": False,
        }
        try:
            response = self.session.post(
                self.responses_url,
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                },
                json=request_payload,
                timeout=self.timeout_seconds,
            )
        except requests.RequestException as exc:
            raise ListingContractError("unable to call OpenAI Responses API") from exc
        if not 200 <= response.status_code < 300:
            raise ListingContractError(f"OpenAI Responses API failed with HTTP {response.status_code}")
        try:
            response_payload = response.json()
        except (TypeError, ValueError) as exc:
            raise ListingContractError("OpenAI Responses API returned invalid JSON") from exc
        if not isinstance(response_payload, dict):
            raise _RetryableStructuredOutputError("OpenAI Responses API returned a non-object response")
        _validate_response_status(response_payload)
        output_text = _extract_output_text(response_payload)
        try:
            decoded = json.loads(output_text)
        except (TypeError, json.JSONDecodeError) as exc:
            raise _RetryableStructuredOutputError("OpenAI structured output is not valid JSON") from exc
        if not isinstance(decoded, dict):
            raise _RetryableStructuredOutputError("OpenAI structured output must be a JSON object")
        usage = response_payload.get("usage") if isinstance(response_payload.get("usage"), dict) else {}
        self.call_history.append(
            ListingLlmCallMetadata(
                step=contract.step,
                provider="openai",
                model=str(response_payload.get("model") or model),
                mode="api",
                response_id=str(response_payload["id"]) if response_payload.get("id") else None,
                input_tokens=_optional_int(usage.get("input_tokens")),
                output_tokens=_optional_int(usage.get("output_tokens")),
            )
        )
        return decoded


def _extract_output_text(payload: dict[str, Any]) -> str:
    direct = payload.get("output_text")
    if isinstance(direct, str) and direct.strip():
        return direct
    for item in payload.get("output") or []:
        if not isinstance(item, dict) or item.get("type") != "message":
            continue
        for content in item.get("content") or []:
            if not isinstance(content, dict):
                continue
            if content.get("type") == "refusal":
                raise ListingContractError("OpenAI refused the listing request")
            if content.get("type") == "output_text" and isinstance(content.get("text"), str):
                return content["text"]
    raise _RetryableStructuredOutputError("OpenAI Responses API returned no output text")


def _validate_response_status(payload: dict[str, Any]) -> None:
    status = payload.get("status")
    if status == "incomplete":
        details = payload.get("incomplete_details")
        reason = details.get("reason") if isinstance(details, dict) else None
        if reason == "max_output_tokens":
            raise _RetryableStructuredOutputError(
                "OpenAI structured output was truncated by max_output_tokens"
            )
        raise ListingContractError(f"OpenAI Responses API returned incomplete status: {reason or 'unknown'}")
    if status in {"failed", "cancelled", "queued", "in_progress"}:
        raise ListingContractError(f"OpenAI Responses API returned {status} status")


def _optional_int(value: object) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None
