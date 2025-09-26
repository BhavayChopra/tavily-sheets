"""Celery task definitions for enrichment."""

from __future__ import annotations

import logging
from typing import List

from celery import Celery

from backend.models import BatchEnrichmentRequest, BatchEnrichmentResult, RowEnrichmentResult
from backend.pipeline import EnrichmentPipeline
from config.config import settings

logger = logging.getLogger(__name__)


celery_app = Celery("enrichment")
celery_app.conf.update(
    broker_url=settings.celery_broker_url,
    result_backend=settings.celery_result_backend,
    task_soft_time_limit=settings.celery_task_soft_time_limit,
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
)

celery_app.conf.task_annotations = {
    "backend.tasks.enrich_batch": {"rate_limit": f"{settings.brave_rate_limit_per_minute}/m"}
}

_pipeline = EnrichmentPipeline()


@celery_app.task(name="backend.tasks.enrich_batch")
def enrich_batch(payload: dict) -> dict:
    request = BatchEnrichmentRequest.model_validate(payload)
    results: List[RowEnrichmentResult] = []

    for idx, row_request in enumerate(request.rows):
        context = row_request.context
        fields = row_request.target_fields
        result = _pipeline.enrich_row(context, fields, row_index=row_request.row_index if row_request.row_index is not None else idx)
        results.append(result)

    batch = BatchEnrichmentResult(rows=results)
    logger.info("Enriched %s rows", len(results))
    return batch.model_dump()


