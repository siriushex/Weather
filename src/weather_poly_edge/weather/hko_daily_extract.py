from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import httpx

from weather_poly_edge.config import SETTINGS
from weather_poly_edge.models.types import EventSpec, ObservationRecord, TemperatureUnit


class HkoDailyExtractClient:
    MONTHLY_URL = "https://www.weather.gov.hk/cis/dailyExtract/dailyExtract_{year}{month:02d}.xml"
    YEARLY_URL = "https://www.weather.gov.hk/cis/dailyExtract/dailyExtract_{year}.xml"

    def __init__(self, timeout: float | None = None) -> None:
        self.timeout = timeout or SETTINGS.request_timeout_seconds
        self._payload_cache: dict[tuple[int, int | None], dict] = {}
        self._daily_high_cache: dict[str, float | None] = {}

    def fetch_recent_observations(self, station_code: str, hours: int = 36) -> list[ObservationRecord]:
        return []

    def fetch_daily_high(self, event_spec: EventSpec) -> float | None:
        local_now = datetime.now(ZoneInfo(event_spec.settlement_rule.local_timezone)).date()
        if event_spec.settlement_rule.contract_date >= local_now:
            return None

        cache_key = f"{event_spec.settlement_rule.contract_date.isoformat()}:{event_spec.settlement_rule.unit.value}"
        if cache_key in self._daily_high_cache:
            return self._daily_high_cache[cache_key]

        contract_date = event_spec.settlement_rule.contract_date
        payload = self._fetch_monthly_payload(contract_date.year, contract_date.month)
        daily_max = self.extract_daily_max(payload, contract_date.month, contract_date.day)
        if daily_max is None:
            payload = self._fetch_yearly_payload(contract_date.year)
            daily_max = self.extract_daily_max(payload, contract_date.month, contract_date.day)
        if daily_max is None:
            self._daily_high_cache[cache_key] = None
            return None
        if event_spec.settlement_rule.unit == TemperatureUnit.CELSIUS:
            self._daily_high_cache[cache_key] = daily_max
            return daily_max
        converted = daily_max * 9.0 / 5.0 + 32.0
        self._daily_high_cache[cache_key] = converted
        return converted

    def _fetch_monthly_payload(self, year: int, month: int) -> dict:
        cache_key = (year, month)
        if cache_key not in self._payload_cache:
            url = self.MONTHLY_URL.format(year=year, month=month)
            response = httpx.get(url, timeout=self.timeout)
            response.raise_for_status()
            self._payload_cache[cache_key] = response.json()
        return self._payload_cache[cache_key]

    def _fetch_yearly_payload(self, year: int) -> dict:
        cache_key = (year, None)
        if cache_key not in self._payload_cache:
            url = self.YEARLY_URL.format(year=year)
            response = httpx.get(url, timeout=self.timeout)
            response.raise_for_status()
            self._payload_cache[cache_key] = response.json()
        return self._payload_cache[cache_key]

    @staticmethod
    def extract_daily_max(payload: dict, month: int, day: int) -> float | None:
        months = payload.get("stn", {}).get("data") or []
        for month_block in months:
            if int(month_block.get("month")) != month:
                continue
            for row in month_block.get("dayData") or []:
                if int(row[0]) != day:
                    continue
                value = str(row[2]).strip()
                if not value:
                    return None
                return float(value)
        return None
