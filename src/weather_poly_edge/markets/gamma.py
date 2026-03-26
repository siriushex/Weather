from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx

from weather_poly_edge.config import SETTINGS
from weather_poly_edge.models.types import EventSpec, ManualReviewEvent
from weather_poly_edge.settlement.parser import classify_event
from weather_poly_edge.storage.files import write_json, write_models_json


class GammaClient:
    def __init__(self, base_url: str | None = None, timeout: float | None = None) -> None:
        self.base_url = base_url or SETTINGS.gamma_url
        self.timeout = timeout or SETTINGS.request_timeout_seconds

    def _client(self) -> httpx.Client:
        return httpx.Client(base_url=self.base_url, timeout=self.timeout)

    def list_events(self, limit: int | None = None) -> list[dict[str, Any]]:
        page_size = limit or SETTINGS.event_page_size
        offset = 0
        events: list[dict[str, Any]] = []
        with self._client() as client:
            while True:
                response = client.get(
                    "/events",
                    params={
                        "limit": page_size,
                        "offset": offset,
                        "active": "true",
                        "closed": "false",
                        "archived": "false",
                    },
                )
                response.raise_for_status()
                batch = response.json()
                if not batch:
                    break
                events.extend(batch)
                if len(batch) < page_size:
                    break
                offset += page_size
        return events

    def discover_temperature_events(self) -> tuple[list[EventSpec], list[ManualReviewEvent], list[dict[str, Any]]]:
        raw_events = [
            event
            for event in self.list_events()
            if "highest temperature" in event.get("title", "").lower()
        ]
        validated: list[EventSpec] = []
        review: list[ManualReviewEvent] = []
        for raw_event in raw_events:
            classified = classify_event(raw_event, SETTINGS.supported_source_families)
            if isinstance(classified, EventSpec):
                validated.append(classified)
            else:
                review.append(classified)
        return validated, review, raw_events

    def persist_discovery(
        self,
        validated: list[EventSpec],
        review: list[ManualReviewEvent],
        raw_events: list[dict[str, Any]],
        output_dir: Path | None = None,
    ) -> None:
        target = output_dir or SETTINGS.processed_dir
        write_models_json(target / "validated_events.json", validated)
        write_models_json(target / "manual_review_events.json", review)
        write_json(target / "raw_temperature_events.json", raw_events)

