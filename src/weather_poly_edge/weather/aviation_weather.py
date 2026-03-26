from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx

from weather_poly_edge.config import SETTINGS
from weather_poly_edge.models.types import EventSpec, ObservationRecord, TemperatureUnit
from weather_poly_edge.weather.hko_daily_extract import HkoDailyExtractClient
from weather_poly_edge.weather.noaa_timeseries import NoaaTimeseriesClient


class AviationWeatherClient:
    BASE_URL = "https://aviationweather.gov/api/data/metar"

    def __init__(self, timeout: float | None = None) -> None:
        self.timeout = timeout or SETTINGS.request_timeout_seconds
        self._recent_cache: dict[str, tuple[int, list[ObservationRecord]]] = {}
        self._daily_high_cache: dict[tuple[str, str, str], float | None] = {}
        self.noaa = NoaaTimeseriesClient(timeout=self.timeout)
        self.hko = HkoDailyExtractClient(timeout=self.timeout)

    def fetch_recent_observations(self, station_code: str, hours: int = 36) -> list[ObservationRecord]:
        cached = self._recent_cache.get(station_code)
        if cached and cached[0] >= hours:
            return cached[1]

        with httpx.Client(timeout=self.timeout) as client:
            response = client.get(
                self.BASE_URL,
                params={"ids": station_code, "format": "json", "hours": hours},
            )
            response.raise_for_status()
            payload = response.json()

        observations: list[ObservationRecord] = []
        for row in payload:
            if row.get("temp") is None:
                continue
            observations.append(
                ObservationRecord(
                    observed_at=datetime.fromtimestamp(int(row["obsTime"]), UTC),
                    station_code=station_code,
                    unit=TemperatureUnit.CELSIUS,
                    temperature=float(row["temp"]),
                    source_family="aviation_weather",
                )
            )
        self._recent_cache[station_code] = (hours, observations)
        return observations

    def fetch_daily_high(self, event_spec: EventSpec) -> float | None:
        if event_spec.settlement_rule.source_family == "noaa":
            return self.noaa.fetch_daily_high(event_spec)
        if event_spec.settlement_rule.source_family == "hko":
            return self.hko.fetch_daily_high(event_spec)

        cache_key = (
            event_spec.settlement_rule.station_code,
            event_spec.settlement_rule.contract_date.isoformat(),
            event_spec.settlement_rule.unit.value,
        )
        if cache_key in self._daily_high_cache:
            return self._daily_high_cache[cache_key]

        delta_days = max(
            1,
            (datetime.now(UTC).date() - event_spec.settlement_rule.contract_date).days + 1,
        )
        observations = self.fetch_recent_observations(
            event_spec.settlement_rule.station_code,
            hours=max(72, min(delta_days * 24 + 24, 24 * 30)),
        )
        tz = ZoneInfo(event_spec.settlement_rule.local_timezone)
        local_date = event_spec.settlement_rule.contract_date
        matching = [
            obs.temperature
            for obs in observations
            if obs.observed_at.astimezone(tz).date() == local_date
        ]
        if not matching:
            self._daily_high_cache[cache_key] = None
            return None
        high_c = max(matching)
        if event_spec.settlement_rule.unit.value == "C":
            self._daily_high_cache[cache_key] = high_c
            return high_c
        converted = high_c * 9.0 / 5.0 + 32.0
        self._daily_high_cache[cache_key] = converted
        return converted

    def attach_recent_observations(self, bundle, event_spec: EventSpec):
        if event_spec.settlement_rule.source_family == "noaa":
            observations = self.noaa.fetch_recent_observations(event_spec.settlement_rule.station_code)
            return bundle.model_copy(update={"observations": observations})
        if event_spec.settlement_rule.source_family == "hko":
            observations = self.hko.fetch_recent_observations(event_spec.settlement_rule.station_code)
            return bundle.model_copy(update={"observations": observations})
        observations = self.fetch_recent_observations(event_spec.settlement_rule.station_code)
        return bundle.model_copy(update={"observations": observations})
