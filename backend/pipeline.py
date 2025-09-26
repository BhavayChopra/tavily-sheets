"""High-level enrichment pipeline combining Gemini and Brave."""

from __future__ import annotations

import logging
from typing import Dict, List

from backend.extractor import ContactFallback, GeminiExtractor
from backend.models import FieldExtraction, RowContext, RowEnrichmentResult
from config.config import settings
from tenacity import RetryError

logger = logging.getLogger(__name__)


class EnrichmentPipeline:
    """Gemini-first enrichment with Brave fallback for contact fields."""

    def __init__(self) -> None:
        self._gemini = GeminiExtractor()
        self._contact_fallback = ContactFallback()
        self._contact_fields = set(settings.enrichment_contact_fields)

    def enrich_row(self, context: RowContext, target_fields: List[str], row_index: int | None = None) -> RowEnrichmentResult:
        try:
            initial = self._gemini.extract(context, target_fields)
        except RetryError as exc:  # pragma: no cover - defensive catch
            logger.exception("Gemini extractor exhausted retries for %s", context.name, exc_info=exc)
            initial = {field: FieldExtraction(value="Information not found") for field in target_fields}
        except Exception as exc:  # pragma: no cover - defensive catch
            logger.exception("Gemini extractor failed unexpectedly for %s", context.name, exc_info=exc)
            initial = {field: FieldExtraction(value="Information not found") for field in target_fields}

        missing_contacts = [field for field in target_fields if field in self._contact_fields and initial[field].value == "Information not found"]
        if missing_contacts:
            logger.info("Running Brave fallback for %s fields: %s", context.name, missing_contacts)
            fallback_results = self._contact_fallback.enrich_missing_contacts(context, missing_contacts)
            for field, extraction in fallback_results.items():
                if extraction.value != "Information not found":
                    initial[field] = extraction

        missing_fields = [field for field, extraction in initial.items() if extraction.value == "Information not found"]
        return RowEnrichmentResult(name=context.name, fields=initial, missing_fields=missing_fields, row_index=row_index)


