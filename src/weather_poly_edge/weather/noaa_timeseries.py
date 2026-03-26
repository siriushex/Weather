from __future__ import annotations

from datetime import datetime
import re
from zoneinfo import ZoneInfo

import httpx

from weather_poly_edge.config import SETTINGS
from weather_poly_edge.models.types import EventSpec, ObservationRecord, TemperatureUnit


class NoaaTimeseriesClient:
    TOKEN_URL = "https://www.weather.gov/source/wrh/apiKey.js"
    API_URL = "https://api.synopticdata.com/v2/stations/timeseries"
    TOKEN_PATTERN = re.compile(r"mesoToken='(?P<token>[a-z0-9]+)'", re.IGNORECASE)

    def __init__(self, timeout: float | None = None) -> None:
        self.timeout = timeout or SETTINGS.request_timeout_seconds
        self._token: str | None = None
        self._recent_cache: dict[tuple[str, int], list[ObservationRecord]] = {}
        self._daily_high_cache: dict[tuple[str, str, str], float | None] = {}

    @classmethod
    def extract_public_token(cls, body: str) -> str:
        match = cls.TOKEN_PATTERN.search(body)
        if not match:
            raise RuntimeError("NOAA Synoptic token not found in public apiKey.js")
        return match.group("token")

    def _get_token(self) -> str:
        if self._token is not None:
            return self._token
        response = httpx.get(self.TOKEN_URL, timeout=self.timeout)
        response.raise_for_status()
        self._token = self.extract_public_token(response.text)
        return self._token

    @staticmethod
    def _headers(station_code: str) -> dict[str, str]:
        code = station_code.upper()
        return {
            "Referer": f"https://www.weather.gov/wrh/timeseries?site={code}",
            "Origin": "https://www.weather.gov",
            "User-Agent": "Mozilla/5.0",
        }

    def _request(self, station_code: str, params: dict[str, str]) -> dict:
        base_params = {
            "STID": station_code.upper(),
            "showemptystations": "1",
            "complete": "1",
            "units": "temp|C",
            "token": self._get_token(),
            "obtimezone": "local",
        }
        response = httpx.get(
            self.API_URL,
            params=base_params | params,
            headers=self._headers(station_code),
            timeout=self.timeout,
        )
        response.raise_for_status()
        payload = response.json()
        summary = payload.get("SUMMARY", {})
        if summary.get("RESPONSE_MESSAGE") != "OK":
            raise RuntimeError(summary.get("RESPONSE_MESSAGE", "NOAA timeseries request failed"))
        stations = payload.get("STATION") or []
        if not stations:
            return {}
        return stations[0]

    def fetch_recent_observations(self, station_code: str, hours: int = 36) -> list[ObservationRecord]:
        cache_key = (station_code.upper(), hours)
        if cache_key in self._recent_cache:
            return self._recent_cache[cache_key]

        station = self._request(station_code, {"recent": str(hours * 60)})
        observations = self._to_observations(station_code, station)
        self._recent_cache[cache_key] = observations
        return observations

    def fetch_daily_high(self, event_spec: EventSpec) -> float | None:
        local_now = datetime.now(ZoneInfo(event_spec.settlement_rule.local_timezone)).date()
        if event_spec.settlement_rule.contract_date >= local_now:
            return None

        cache_key = (
            event_spec.settlement_rule.station_code,
            event_spec.settlement_rule.contract_date.isoformat(),
            event_spec.settlement_rule.unit.value,
        )
        if cache_key in self._daily_high_cache:
            return self._daily_high_cache[cache_key]

        contract_date = event_spec.settlement_rule.contract_date.strftime("%Y%m%d")
        station = self._request(
            event_spec.settlement_rule.station_code,
            {"start": f"{contract_date}0000", "end": f"{contract_date}2359"},
        )
        observations = self._to_observations(event_spec.settlement_rule.station_code, station)
        temps_c = [obs.temperature for obs in observations]
        if not temps_c:
            self._daily_high_cache[cache_key] = None
            return None
        high_c = max(temps_c)
        if event_spec.settlement_rule.unit == TemperatureUnit.CELSIUS:
            self._daily_high_cache[cache_key] = high_c
            return high_c
        converted = high_c * 9.0 / 5.0 + 32.0
        self._daily_high_cache[cache_key] = converted
        return converted

    @staticmethod
    def _to_observations(station_code: str, station_payload: dict) -> list[ObservationRecord]:
        observations = station_payload.get("OBSERVATIONS", {})
        timestamps = observations.get("date_time") or []
        temps = observations.get("air_temp_set_1") or []
        records: list[ObservationRecord] = []
        for observed_at, temperature in zip(timestamps, temps):
            if temperature is None:
                continue
            records.append(
                ObservationRecord(
                    observed_at=datetime.fromisoformat(observed_at),
                    station_code=station_code.upper(),
                    unit=TemperatureUnit.CELSIUS,
                    temperature=float(temperature),
                    source_family="noaa",
                )
            )
        return records
