"""Typed models used across enrichment services."""

from __future__ import annotations

from typing import Dict, List, Optional

from pydantic import BaseModel, Field


class RowContext(BaseModel):
    """Information describing the person/row to enrich."""

    name: str
    hospital_name: Optional[str] = None
    address: Optional[str] = None
    phone: Optional[str] = None
    extras: Dict[str, str] = Field(default_factory=dict)
    extra_columns: Dict[str, str] = Field(default_factory=dict)


class RowEnrichmentRequest(BaseModel):
    """Request payload for a single row enrichment."""

    context: RowContext
    target_fields: List[str]
    row_index: Optional[int] = None


class FieldExtraction(BaseModel):
    """Value and provenance for a single extracted field."""

    value: str
    sources: List[str] = Field(default_factory=list)


class RowEnrichmentResult(BaseModel):
    """Aggregated result for a row enrichment."""

    name: str
    fields: Dict[str, FieldExtraction]
    missing_fields: List[str] = Field(default_factory=list)
    row_index: Optional[int] = None


class BatchEnrichmentRequest(BaseModel):
    """Batch payload accepted by the API/Celery task."""

    rows: List[RowEnrichmentRequest]


class BatchEnrichmentResult(BaseModel):
    """Result of a batch enrichment task."""

    rows: List[RowEnrichmentResult]


