"""Gemini-first field extraction with optional Brave fallback."""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional, Tuple, Union
from urllib.parse import urlparse

from google import genai
from google.genai import types
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from tenacity import retry, stop_after_attempt, wait_exponential

from backend.brave_client import BraveSearchClient
from backend.models import FieldExtraction, RowContext
from backend.prompts import render_template
from config.config import gemini_client, settings

logger = logging.getLogger(__name__)

NOT_FOUND = "Information not found"

GENERIC_EMAIL_DOMAINS = {
    "gmail.com",
    "yahoo.com",
    "hotmail.com",
    "outlook.com",
    "icloud.com",
    "aol.com",
}

EMAIL_REGEX = re.compile(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", re.IGNORECASE)
PHONE_REGEX = re.compile(
    r"(?:\+?1[\s.-]?)?(?:\(?\d{3}\)?[\s.-]?)\d{3}[\s.-]\d{4}(?:\s*(?:ext|x|extension)\s*\d{1,5})?",
    re.IGNORECASE,
)
PHONE_PRIORITY_TERMS = ("clinic", "office", "department", "surgery", "contact", "hospital")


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
                sources.append(_ensure_url_scheme(url))
    # Preserve order and uniqueness
    return list(dict.fromkeys(sources))


def _ensure_url_scheme(url: str) -> str:
    """Guarantee URLs include an explicit scheme so the UI can render them."""

    if not url:
        return url
    parsed = urlparse(url)
    if parsed.scheme:
        return url
    if url.startswith("//"):
        return f"https:{url}"
    return f"https://{url.lstrip('/')}"


def _strip_json_code_fence(text: str) -> str:
    """Remove Markdown code fences (```json ...) from model outputs."""

    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned[3:]
        if cleaned.lstrip().startswith("json"):
            cleaned = cleaned.lstrip()[4:]
        if "```" in cleaned:
            cleaned = cleaned.split("```", 1)[0]
    return cleaned.strip()


def _extract_json_snippet(text: str) -> Optional[str]:
    """Attempt to locate the first valid JSON object within free-form text."""

    start = text.find("{")
    while start != -1:
        depth = 0
        for idx in range(start, len(text)):
            char = text[idx]
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    candidate = text[start : idx + 1]
                    try:
                        json.loads(candidate)
                    except json.JSONDecodeError:
                        break
                    else:
                        return candidate
        start = text.find("{", start + 1)
    return None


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
        if not value or value == NOT_FOUND:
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

    cleaned = _strip_json_code_fence(payload)

    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        snippet = _extract_json_snippet(cleaned)
        if snippet is None:
            return None
        try:
            data = json.loads(snippet)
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
            return {field: FieldExtraction(value=NOT_FOUND) for field in target_fields}

        raw_payload = _parse_response_payload(response)
        if raw_payload is None:
            logger.warning("Gemini returned empty payload for %s", context.name)
            return {field: FieldExtraction(value=NOT_FOUND) for field in target_fields}

        validated_payload = _validate_payload(raw_payload)
        sources = _collect_sources(response)

        results: Dict[str, FieldExtraction] = {}
        for field in target_fields:
            raw_value = validated_payload.get(field)
            normalised_value = _sanitize_value(raw_value)
            if not normalised_value:
                results[field] = FieldExtraction(value=NOT_FOUND)
            else:
                results[field] = FieldExtraction(value=normalised_value, sources=sources)

        return results


class ContactFallback:
    """Fallback extractor leveraging Brave Search plus Gemini Lite parsing."""

    def __init__(self) -> None:
        self._client = BraveSearchClient()
        self._gemini = gemini_client
        self._model = settings.gemini_contact_model or settings.gemini_default_model
        self._max_results = 18

    def enrich_missing_contacts(self, context: RowContext, missing_fields: List[str]) -> Dict[str, FieldExtraction]:
        if not missing_fields:
            return {}

        queries = self._generate_queries(context, missing_fields)
        aggregated_results = self._collect_results(queries)
        if not aggregated_results:
            return {field: FieldExtraction(value=NOT_FOUND) for field in missing_fields}

        llm_results = self._llm_extract_contacts(context, missing_fields, aggregated_results, queries)
        output: Dict[str, FieldExtraction] = {
            field: extraction for field, extraction in llm_results.items() if extraction.value != NOT_FOUND
        }

        heuristic_results = self._heuristic_contact_scan(context, missing_fields, aggregated_results)
        for field, extraction in heuristic_results.items():
            if field not in output or output[field].value == NOT_FOUND:
                output[field] = extraction

        if any(field not in output for field in missing_fields):
            fallback_candidates = self._fallback_from_domains(aggregated_results, missing_fields)
            for field, extraction in fallback_candidates.items():
                if field not in output or output[field].value == NOT_FOUND:
                    output[field] = extraction

        for field in missing_fields:
            output.setdefault(field, FieldExtraction(value=NOT_FOUND))

        return output

    def _generate_queries(self, context: RowContext, missing_fields: List[str]) -> List[str]:
        identifiers = [f'"{context.name}"']
        if context.hospital_name:
            identifiers.append(f'"{context.hospital_name}"')
        if context.phone:
            identifiers.append(context.phone)

        extras = [value for value in context.extras.values() if value]
        identifiers.extend(extras[:3])

        base = " ".join(filter(None, identifiers))
        hospital = context.hospital_name or ""

        candidate_queries: List[str] = []
        candidate_queries.append(f"{base} hospital contact email phone")
        if hospital:
            candidate_queries.append(f"{hospital} admissions contact email phone")

        if "email" in missing_fields:
            candidate_queries.extend(
                [
                    f"{base} physician email address",
                    f"{context.name} {hospital} email",
                    f"{context.name} practice email contact",
                ]
            )
        if "phone" in missing_fields:
            candidate_queries.extend(
                [
                    f"{base} clinic phone number",
                    f"{hospital} switchboard phone number",
                ]
            )
        if "linkedin_url" in missing_fields:
            candidate_queries.append(f"{context.name} linkedin surgeon")
        if "personal_website" in missing_fields:
            candidate_queries.append(f"{context.name} biography profile website")

        candidate_queries.append(f"{base} contact directory")

        deduped: List[str] = []
        for query in candidate_queries:
            cleaned = " ".join(query.split())
            if not cleaned or cleaned in deduped:
                continue
            deduped.append(cleaned)
            if len(deduped) >= 6:
                break

        return deduped or [f"{base} contact"]

    def _collect_results(self, queries: List[str]) -> List[Dict[str, str]]:
        aggregated: List[Dict[str, str]] = []
        seen_urls: set[str] = set()

        for query in queries:
            try:
                results = self._client.search(query, count=10)
            except Exception as exc:  # pragma: no cover - defensive catch
                logger.warning("Brave search failed for query '%s': %s", query, exc)
                continue

            for result in results:
                url = result.get("url") or ""
                if url and url in seen_urls:
                    continue
                aggregated.append(result)
                if url:
                    seen_urls.add(url)
                if len(aggregated) >= self._max_results:
                    break
            if len(aggregated) >= self._max_results:
                break

        return aggregated

    def _llm_extract_contacts(
        self,
        context: RowContext,
        missing_fields: List[str],
        aggregated_results: List[Dict[str, str]],
        queries: List[str],
    ) -> Dict[str, FieldExtraction]:
        web_context = self._client.summarise_results(aggregated_results[: self._max_results])
        prompt = render_template(
            "contact_fallback.j2",
            {
                "context": context.model_dump(),
                "query": queries[0] if queries else context.name,
                "fields": missing_fields,
                "web_context": web_context,
            },
        )

        request_content = types.Content(role="user", parts=[types.Part(text=prompt)])

        try:
            response = self._gemini.models.generate_content(
                model=self._model,
                contents=[request_content],
                config=types.GenerateContentConfig(response_mime_type="application/json"),
            )
        except Exception as exc:  # pragma: no cover - defensive catch
            logger.exception("Gemini contact fallback failed for %s", context.name, exc_info=exc)
            return {field: FieldExtraction(value=NOT_FOUND) for field in missing_fields}

        payload = _parse_response_payload(response)
        if payload is None:
            return {field: FieldExtraction(value=NOT_FOUND) for field in missing_fields}

        output: Dict[str, FieldExtraction] = {}
        field_entries = payload.get("fields", []) if isinstance(payload, dict) else []
        for entry in field_entries or []:
            name = entry.get("name")
            if name in missing_fields:
                value = _sanitize_value(entry.get("value")) or NOT_FOUND
                urls = entry.get("sources", []) or [res.get("url", "") for res in aggregated_results if res.get("url")]
                unique_urls = [url for url in dict.fromkeys(urls) if url]
                normalised_sources = [_ensure_url_scheme(url) for url in unique_urls]
                if name == "email" and value != NOT_FOUND and "@" not in value:
                    value = NOT_FOUND
                if name == "phone" and value != NOT_FOUND:
                    value = _normalise_phone(value)
                output[name] = FieldExtraction(value=value, sources=normalised_sources)

        return output

    def _heuristic_contact_scan(
        self,
        context: RowContext,
        missing_fields: List[str],
        aggregated_results: List[Dict[str, str]],
    ) -> Dict[str, FieldExtraction]:
        if not aggregated_results:
            return {}

        hospital_fragment = context.hospital_name.lower() if context.hospital_name else ""

        best_email: Optional[Tuple[str, str, int]] = None  # value, source_url, score
        best_phone: Optional[Tuple[str, str, int]] = None  # value, source_url, score

        for result in aggregated_results:
            url = result.get("url", "")
            title = result.get("title", "")
            snippet = result.get("snippet", "")
            combined_text = " ".join(filter(None, [title, snippet, url]))
            lower_text = combined_text.lower()

            if "email" in missing_fields:
                email_candidate: Optional[str] = None
                if url.lower().startswith("mailto:"):
                    email_candidate = url.split("mailto:", 1)[1].split("?", 1)[0]
                else:
                    match = EMAIL_REGEX.search(combined_text)
                    if match:
                        email_candidate = match.group(0)

                if email_candidate:
                    email_candidate = email_candidate.strip()
                    domain = email_candidate.split("@")[-1].lower()
                    score = 0
                    if hospital_fragment and hospital_fragment in lower_text:
                        score += 4
                    if domain and domain in (url or "").lower():
                        score += 3
                    if domain.endswith(('.edu', '.org', '.ca', '.uk')):
                        score += 1
                    if any(term in lower_text for term in ("email", "contact")):
                        score += 1
                    if domain in GENERIC_EMAIL_DOMAINS:
                        score -= 2

                    if best_email is None or score > best_email[2]:
                        source_url = url
                        if source_url.lower().startswith("mailto:") and domain:
                            source_url = f"https://{domain}"
                        best_email = (email_candidate.lower(), source_url, score)

            if "phone" in missing_fields:
                match = PHONE_REGEX.search(combined_text)
                if match:
                    raw_phone = match.group(0)
                    normalised_phone = _normalise_phone(raw_phone)
                    if normalised_phone != NOT_FOUND:
                        score = 0
                        if hospital_fragment and hospital_fragment in lower_text:
                            score += 4
                        if any(term in lower_text for term in PHONE_PRIORITY_TERMS):
                            score += 2
                        if "ext" in lower_text or "extension" in lower_text:
                            score += 1
                        if best_phone is None or score > best_phone[2]:
                            source_url = url
                            if source_url.lower().startswith("tel:") and context.hospital_name:
                                source_url = f"https://{_domain_from_string(context.hospital_name)}"
                            best_phone = (normalised_phone, source_url, score)

        results: Dict[str, FieldExtraction] = {}
        if "email" in missing_fields and best_email and best_email[2] >= 0:
            value, source_url, _ = best_email
            sources = [_ensure_url_scheme(source_url)] if source_url else []
            results["email"] = FieldExtraction(value=value, sources=sources)

        if "phone" in missing_fields and best_phone and best_phone[2] >= 0:
            value, source_url, _ = best_phone
            sources = [_ensure_url_scheme(source_url)] if source_url else []
            results["phone"] = FieldExtraction(value=value, sources=sources)

        return results

    def _fallback_from_domains(
        self,
        aggregated_results: List[Dict[str, str]],
        missing_fields: List[str],
    ) -> Dict[str, FieldExtraction]:
        fallback: Dict[str, FieldExtraction] = {}
        domain_counts: Dict[str, int] = {}
        for item in aggregated_results:
            domain = self._domain_from_url(item.get("url", ""))
            if not domain:
                continue
            domain_counts[domain] = domain_counts.get(domain, 0) + 1

        if not domain_counts:
            return fallback

        primary_domain = max(domain_counts.items(), key=lambda kv: kv[1])[0]
        contact_url = _ensure_url_scheme(primary_domain)

        if "email" in missing_fields:
            fallback_email = f"info@{primary_domain}"
            fallback["email"] = FieldExtraction(value=fallback_email, sources=[contact_url])

        if "personal_website" in missing_fields:
            fallback["personal_website"] = FieldExtraction(value=contact_url, sources=[contact_url])

        return fallback

    @staticmethod
    def _domain_from_url(url: str) -> str:
        if not url:
            return ""
        parsed = urlparse(url)
        netloc = parsed.netloc or parsed.path.split("/")[0]
        netloc = netloc.lstrip("www.")
        return netloc


def _normalise_phone(value: str) -> str:
    digits = [char for char in value if char.isdigit()]
    if len(digits) < 7:
        return NOT_FOUND
    if digits[0] == "1" and len(digits) > 10:
        digits = digits[1:]
    if len(digits) == 10:
        return f"({''.join(digits[0:3])}) {''.join(digits[3:6])}-{''.join(digits[6:10])}"
    return value.strip()


def _domain_from_string(text: str) -> str:
    slug = text.lower().strip()
    slug = slug.replace("&", "and").replace(" ", "-")
    slug = re.sub(r"[^a-z0-9-]", "", slug)
    return f"{slug}.com" if slug else ""


