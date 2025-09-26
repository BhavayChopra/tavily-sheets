"""FastAPI entrypoint for the simplified enrichment service."""

import json
import os
from typing import Dict

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.models import BatchEnrichmentRequest
from backend.tasks import enrich_batch

app = FastAPI(title="Sylke Enrichment API", version="2.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.post("/api/enrich-medical/batch")
async def submit_batch(payload: BatchEnrichmentRequest) -> dict:
    task = enrich_batch.delay(payload.model_dump())
    return {"task_id": task.id}


@app.get("/api/enrich-medical/batch/{task_id}")
async def get_batch_status(task_id: str) -> dict:
    async_result = enrich_batch.AsyncResult(task_id)
    if async_result.ready():
        result = async_result.result
        return {"status": "completed", "result": result}
    return {"status": async_result.status.lower()}


@app.get("/api/config/fields")
async def get_field_config() -> Dict:
    config_path = os.path.join(os.path.dirname(__file__), "config", "fields.json")
    with open(config_path, "r", encoding="utf-8") as f:
        return json.load(f)


@app.get("/")
async def health_check() -> dict:
    return {"status": "healthy"}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app:app", host="0.0.0.0", port=8000, reload=True)


