"""Centralised Redis client factory."""

from __future__ import annotations

from functools import lru_cache
from typing import Optional

import redis

from config.config import settings


def _build_redis_url(db: Optional[int]) -> str:
    base_uri = settings.redis_connection_uri.rstrip("/")
    if db is None:
        return base_uri
    return f"{base_uri}/{db}"


@lru_cache(maxsize=8)
def get_redis_client(*, db: Optional[int] = None, decode_responses: bool = True) -> redis.Redis:
    """Return a configured Redis client using shared application settings."""

    url = _build_redis_url(db)
    return redis.from_url(url, decode_responses=decode_responses)


__all__ = ["get_redis_client"]


