"""Gemini-first field extraction with optional Brave fallback."""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional, Union

from google import genai
from google.genai import types
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from tenacity import retry, stop_after_attempt, wait_exponential

from backend.brave_client import BraveSearchClient
from backend.models import FieldExtraction, RowContext
from backend.prompts import render_template
from config.config import gemini_client, settings

logger = logging.getLogger(__name__)


def _extract_first_text(response: types.GenerateContentResponse) -> str | None:
    """Return the first textual part from a generate_content response."""

    for candidate in response.candidates or []:
        content = candidate.content
        if not content:
            continue
        for part in content.parts or []:
            if part.text:
                return part.text
    # Fallback to convenience attribute exposed by SDK when available.
    return getattr(response, "text", None)


def _collect_sources(response: types.GenerateContentResponse) -> List[str]:
    """Extract unique supporting source URLs from grounding metadata."""

    sources: List[str] = []
    for candidate in getattr(response, "candidates", []) or []:
        grounding = getattr(candidate, "grounding_metadata", None)
        if not grounding:
            continue

        supporting_content = getattr(grounding, "supporting_content", None) or []
        for support in supporting_content:
            source = getattr(support, "source", None) or {}
            url = getattr(source, "uri", None)
            if url:
                sources.append(url)
    # Preserve order and uniqueness
    return list(dict.fromkeys(sources))


def _sanitize_value(value: Any) -> Optional[str]:
    """Normalise Gemini outputs into displayable strings."""

    if value is None:
        return None
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, list):
        joined = ", ".join(str(item).strip() for item in value if item)
        return joined or None
    if isinstance(value, dict):
        parts = [f"{key}: {val}" for key, val in value.items() if val]
        return ", ".join(parts) or None
    return str(value)


FIELD_INSTRUCTIONS: Dict[str, str] = {
    "influence_summary": "Focus on research impact, publications, citations, editorial roles, and awards. Limit to 2-4 sentences.",
    "strategic_summary": "Highlight leadership roles, department responsibilities, and institutional influence. Limit to 2-4 sentences.",
    "publication_summary": "Summarise research interests, publication volume, and notable papers. Limit to 2-4 sentences.",
    "email": "Provide professional email address (hospital or academic domains preferred).",
    "phone": "Provide professional office or clinic phone number.",
    "credentials": "List verified medical degrees or certifications (MD, DO, FRCSC, FACS, etc.).",
    "specialty": "Provide the primary medical specialty.",
    "subspecialty": "Provide the medical subspecialty if available.",
    "linkedin_url": "Return the LinkedIn profile URL.",
    "additional_contacts": "List any additional professional contact methods.",
    "personal_website": "Return the professional or personal website URL.",
}


class MedicalProfessionalData(BaseModel):
    """Structured schema for medical professional data extraction."""

    model_config = ConfigDict(extra="allow")

    name: Optional[str] = Field(None, description="Individual's professional name")
    email: Optional[str] = Field(None, description="Professional email address")
    phone: Optional[str] = Field(None, description="Office phone number")
    specialty: Optional[str] = Field(None, description="Medical specialty")
    subspecialty: Optional[str] = Field(None, description="Medical subspecialty")
    credentials: Optional[str] = Field(None, description="Medical credentials (MD, DO, FRCSC, etc.)")
    linkedin_url: Optional[str] = Field(None, description="LinkedIn profile URL")
    hospital_name: Optional[str] = Field(None, description="Primary hospital/clinic name")
    address: Optional[str] = Field(None, description="Practice address")
    additional_contacts: Optional[str] = Field(None, description="Additional contact methods")
    influence_summary: Optional[str] = Field(None, description="2-4 sentences on research influence")
    strategic_summary: Optional[str] = Field(None, description="2-4 sentences on leadership and influence")
    publication_summary: Optional[str] = Field(None, description="2-4 sentences on research interests and publications")
    personal_website: Optional[str] = Field(None, description="Personal website URL")

    @field_validator("influence_summary", "strategic_summary", "publication_summary")
    @classmethod
    def _validate_summary_length(cls, value: Optional[str]) -> Optional[str]:
        if not value or value == "Information not found":
            return value

        text = value.strip()
        if not text:
            return None

        sentences = [sentence.strip() for sentence in text.split(".") if sentence.strip()]
        if len(sentences) > 4:
            sentences = sentences[:4]
        summarised = ". ".join(sentences)
        if not summarised.endswith("."):
            summarised += "."
        if len(summarised) > 400:
            summarised = f"{summarised[:397]}..."
        return summarised


def _build_response_schema(target_fields: List[str]) -> types.Schema:
    """Create a schema tailored to the requested fields."""

    properties = {
        field: types.Schema(type=types.Type.STRING, nullable=True)
        for field in target_fields
    }
    return types.Schema(type=types.Type.OBJECT, properties=properties)


def _parse_response_payload(response: types.GenerateContentResponse) -> Optional[Dict[str, Any]]:
    """Extract structured data from Gemini response."""

    parsed: Optional[Union[BaseModel, Dict[str, Any]]] = getattr(response, "parsed", None)
    if isinstance(parsed, BaseModel):
        return parsed.model_dump(mode="python")
    if isinstance(parsed, dict):
        return parsed

    # Fallback: attempt to load the textual payload.
    payload = _extract_first_text(response)
    if not payload:
        return None

    try:
        data = json.loads(payload)
    except json.JSONDecodeError:
        return None

    if isinstance(data, dict):
        return data
    return None


def _validate_payload(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Run Pydantic validation to normalise summaries while preserving extras."""

    try:
        model = MedicalProfessionalData.model_validate(raw)
    except ValidationError as exc:
        logger.debug("Structured payload validation failed: %s", exc)
        return raw
    normalised = model.model_dump(mode="python")
    # Preserve any keys that may have been added beyond the model definition
    for key, value in raw.items():
        normalised.setdefault(key, value)
    return normalised


class GeminiExtractor:
    """Perform structured extraction via Gemini with web search grounding."""

    def __init__(self) -> None:
        self._model = settings.gemini_default_model

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=1, max=8))
    def extract(self, context: RowContext, target_fields: List[str]) -> Dict[str, FieldExtraction]:
        field_guidance = {
            field: FIELD_INSTRUCTIONS[field]
            for field in target_fields
            if field in FIELD_INSTRUCTIONS
        }
        prompt = render_template(
            "structured_extraction.j2",
            {
                "context": context.model_dump(),
                "target_fields": target_fields,
                "field_guidance": field_guidance,
            },
        )

        schema = _build_response_schema(target_fields)

        request_content = types.Content(role="user", parts=[types.Part(text=prompt)])

        try:
            response = gemini_client.models.generate_content(
                model=self._model,
                contents=[request_content],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=schema,
                    tools=[{"google_search": {}}],
                ),
            )
        except Exception as exc:  # pragma: no cover - defensive catch
            logger.exception("Gemini extraction request failed for %s", context.name, exc_info=exc)
            return {field: FieldExtraction(value="Information not found") for field in target_fields}

        raw_payload = _parse_response_payload(response)
        if raw_payload is None:
            logger.warning("Gemini returned empty payload for %s", context.name)
            return {field: FieldExtraction(value="Information not found") for field in target_fields}

        validated_payload = _validate_payload(raw_payload)
        sources = _collect_sources(response)

        results: Dict[str, FieldExtraction] = {}
        for field in target_fields:
            raw_value = validated_payload.get(field)
            normalised_value = _sanitize_value(raw_value)
            if not normalised_value:
                results[field] = FieldExtraction(value="Information not found")
            else:
                results[field] = FieldExtraction(value=normalised_value, sources=sources)

        return results


class ContactFallback:
    """Fallback extractor leveraging Brave Search results."""

    def __init__(self) -> None:
        self._client = BraveSearchClient()
        self._gemini = gemini_client

    def enrich_missing_contacts(self, context: RowContext, missing_fields: List[str]) -> Dict[str, FieldExtraction]:
        if not missing_fields:
            return {}

        query_terms = [f'"{context.name}"', "contact", "office"] + [context.hospital_name or ""]
        query = " ".join(filter(None, query_terms))
        results = self._client.search(query)
        if not results:
            return {field: FieldExtraction(value="Information not found") for field in missing_fields}

        web_context = self._client.summarise_results(results)
        prompt = render_template(
            "contact_fallback.j2",
            {
                "context": context.model_dump(),
                "query": query,
                "fields": missing_fields,
                "web_context": web_context,
            },
        )

        request_content = types.Content(role="user", parts=[types.Part(text=prompt)])

        try:
            response = self._gemini.models.generate_content(
                model=settings.gemini_default_model,
                contents=[request_content],
                config=types.GenerateContentConfig(response_mime_type="application/json"),
            )
        except Exception as exc:  # pragma: no cover - defensive catch
            logger.exception("Gemini contact fallback failed for %s", context.name, exc_info=exc)
            return {field: FieldExtraction(value="Information not found") for field in missing_fields}

        payload = _parse_response_payload(response)
        if payload is None:
            return {field: FieldExtraction(value="Information not found") for field in missing_fields}

        output: Dict[str, FieldExtraction] = {}
        field_entries = payload.get("fields", []) if isinstance(payload, dict) else []
        for entry in field_entries or []:
            name = entry.get("name")
            if name in missing_fields:
                value = _sanitize_value(entry.get("value")) or "Information not found"
                urls = entry.get("sources", []) or [res.get("url", "") for res in results if res.get("url")]
                output[name] = FieldExtraction(value=value, sources=list(dict.fromkeys(urls)))

        for field in missing_fields:
            output.setdefault(field, FieldExtraction(value="Information not found"))
        return output


