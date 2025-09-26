"""Brave Search API integration."""

from __future__ import annotations

import json
from typing import Dict, List

import httpx

from config.config import settings


class BraveSearchClient:
    """Lightweight Brave Search API client."""

    def __init__(self) -> None:
        self._endpoint = str(settings.brave_search_endpoint)
        self._headers = {
            "Accept": "application/json",
            "X-Subscription-Token": settings.brave_api_key,
        }

    def search(self, query: str, *, count: int = 8) -> List[Dict[str, str]]:
        """Perform a web search and return simplified results."""

        params = {"q": query, "count": count}
        with httpx.Client(timeout=20.0) as client:
            response = client.get(self._endpoint, params=params, headers=self._headers)
            response.raise_for_status()

        payload = response.json()
        web_results = payload.get("web", {}).get("results", [])
        simplified: List[Dict[str, str]] = []
        for item in web_results:
            simplified.append(
                {
                    "title": item.get("title", ""),
                    "url": item.get("url", ""),
                    "snippet": item.get("description", ""),
                }
            )
        return simplified

    @staticmethod
    def summarise_results(results: List[Dict[str, str]]) -> str:
        """Combine Brave snippets into a compact textual context."""

        lines: List[str] = []
        for result in results:
            title = result.get("title", "")
            snippet = result.get("snippet", "")
            url = result.get("url", "")
            lines.append(f"{title}\n{snippet}\nSource: {url}")
        return "\n\n".join(lines)


