from __future__ import annotations

from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

import httpx

from weather_poly_edge.config import SETTINGS
from weather_poly_edge.models.types import EventSpec, ForecastBundle, ProviderForecast
from weather_poly_edge.settlement.registry import resolve_station_info


class OpenMeteoClient:
    FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
    ENSEMBLE_URL = "https://ensemble-api.open-meteo.com/v1/ensemble"

    def __init__(self, timeout: float | None = None) -> None:
        self.timeout = timeout or SETTINGS.request_timeout_seconds

    def fetch_bundle(self, event_spec: EventSpec) -> ForecastBundle:
        station = resolve_station_info(event_spec.settlement_rule.station_code)
        if station is None:
            raise ValueError(f"unsupported station {event_spec.settlement_rule.station_code}")

        forecasts: list[ProviderForecast] = []
        target_date = event_spec.settlement_rule.contract_date
        timezone_name = event_spec.settlement_rule.local_timezone
        now_local = datetime.now(ZoneInfo(timezone_name))
        same_local_day = target_date == now_local.date()

        with httpx.Client(timeout=self.timeout) as client:
            hourly_or_daily_samples = self._fetch_ensemble_samples(
                client=client,
                station=station,
                target_date=target_date,
                timezone_name=timezone_name,
                unit=event_spec.settlement_rule.unit,
                same_local_day=same_local_day,
                now_local=now_local,
            )
            if hourly_or_daily_samples:
                forecasts.append(
                    ProviderForecast(
                        provider="open_meteo_ensemble_gfs",
                        issued_at=datetime.now(UTC),
                        target_date=target_date,
                        station_code=station.station_code,
                        unit=event_spec.settlement_rule.unit,
                        horizon_hours=self._horizon_hours(target_date, timezone_name),
                        high_mean=sum(hourly_or_daily_samples) / len(hourly_or_daily_samples),
                        sample_highs=hourly_or_daily_samples,
                    )
                )

            for model in SETTINGS.preferred_models:
                value = self._fetch_model_high(
                    client=client,
                    station=station,
                    target_date=target_date,
                    timezone_name=timezone_name,
                    unit=event_spec.settlement_rule.unit,
                    model=model,
                    same_local_day=same_local_day,
                    now_local=now_local,
                )
                if value is None:
                    continue
                forecasts.append(
                    ProviderForecast(
                        provider=f"open_meteo_{model}",
                        issued_at=datetime.now(UTC),
                        target_date=target_date,
                        station_code=station.station_code,
                        unit=event_spec.settlement_rule.unit,
                        horizon_hours=self._horizon_hours(target_date, timezone_name),
                        high_mean=value,
                    )
                )

        if not forecasts:
            raise RuntimeError(f"no Open-Meteo forecasts available for {event_spec.slug}")

        return ForecastBundle(
            event_id=event_spec.event_id,
            station_code=station.station_code,
            target_date=target_date,
            local_timezone=event_spec.settlement_rule.local_timezone,
            rule_unit=event_spec.settlement_rule.unit,
            forecasts=forecasts,
        )

    def _common_params(
        self,
        *,
        station,
        target_date: date,
        timezone_name: str,
        unit: TemperatureUnit,
    ) -> dict[str, object]:
        return {
            "latitude": station.latitude,
            "longitude": station.longitude,
            "start_date": target_date.isoformat(),
            "end_date": target_date.isoformat(),
            "timezone": timezone_name,
            "temperature_unit": "fahrenheit" if unit.value == "F" else "celsius",
        }

    def _fetch_ensemble_samples(
        self,
        *,
        client: httpx.Client,
        station,
        target_date: date,
        timezone_name: str,
        unit: TemperatureUnit,
        same_local_day: bool,
        now_local: datetime,
    ) -> list[float]:
        if same_local_day:
            hourly_response = client.get(
                self.ENSEMBLE_URL,
                params=self._common_params(
                    station=station,
                    target_date=target_date,
                    timezone_name=timezone_name,
                    unit=unit,
                )
                | {
                    "hourly": "temperature_2m",
                    "models": "gfs_seamless",
                },
            )
            if hourly_response.is_success:
                hourly = hourly_response.json().get("hourly", {})
                samples = self._remaining_hourly_member_maxes(hourly, target_date, now_local)
                if samples:
                    return samples

        daily_response = client.get(
            self.ENSEMBLE_URL,
            params=self._common_params(
                station=station,
                target_date=target_date,
                timezone_name=timezone_name,
                unit=unit,
            )
            | {
                "daily": "temperature_2m_max",
                "models": "gfs_seamless",
            },
        )
        if not daily_response.is_success:
            return []
        payload = daily_response.json().get("daily", {})
        return [
            float(values[0])
            for key, values in payload.items()
            if key.startswith("temperature_2m_max") and values and values[0] is not None
        ]

    def _fetch_model_high(
        self,
        *,
        client: httpx.Client,
        station,
        target_date: date,
        timezone_name: str,
        unit: TemperatureUnit,
        model: str,
        same_local_day: bool,
        now_local: datetime,
    ) -> float | None:
        if same_local_day:
            hourly_response = client.get(
                self.FORECAST_URL,
                params=self._common_params(
                    station=station,
                    target_date=target_date,
                    timezone_name=timezone_name,
                    unit=unit,
                )
                | {
                    "hourly": "temperature_2m",
                    "models": model,
                },
            )
            if hourly_response.is_success:
                hourly = hourly_response.json().get("hourly", {})
                remaining_max = self._remaining_hourly_max(hourly, target_date, now_local)
                if remaining_max is not None:
                    return remaining_max

        daily_response = client.get(
            self.FORECAST_URL,
            params=self._common_params(
                station=station,
                target_date=target_date,
                timezone_name=timezone_name,
                unit=unit,
            )
            | {
                "daily": "temperature_2m_max",
                "models": model,
            },
        )
        if not daily_response.is_success:
            return None
        daily = daily_response.json().get("daily", {})
        values = daily.get("temperature_2m_max") or []
        if not values or values[0] is None:
            return None
        return float(values[0])

    @staticmethod
    def _remaining_hourly_max(hourly: dict[str, list], target_date: date, now_local: datetime) -> float | None:
        times = hourly.get("time") or []
        values = hourly.get("temperature_2m") or []
        current_hour = now_local.replace(minute=0, second=0, microsecond=0).replace(tzinfo=None)
        filtered = [
            float(value)
            for time_value, value in zip(times, values, strict=False)
            if value is not None
            and datetime.fromisoformat(time_value).date() == target_date
            and datetime.fromisoformat(time_value) >= current_hour
        ]
        return max(filtered) if filtered else None

    @classmethod
    def _remaining_hourly_member_maxes(
        cls,
        hourly: dict[str, list],
        target_date: date,
        now_local: datetime,
    ) -> list[float]:
        keys = [key for key in hourly if key.startswith("temperature_2m")]
        maxes: list[float] = []
        for key in keys:
            values = {"time": hourly.get("time") or [], "temperature_2m": hourly.get(key) or []}
            remaining_max = cls._remaining_hourly_max(values, target_date, now_local)
            if remaining_max is not None:
                maxes.append(remaining_max)
        return maxes

    @staticmethod
    def _horizon_hours(target_date: date, timezone_name: str) -> float:
        local_midday = datetime.combine(
            target_date,
            time(12, 0),
            tzinfo=ZoneInfo(timezone_name),
        )
        now_local = datetime.now(ZoneInfo(timezone_name))
        return max(0.0, (local_midday - now_local).total_seconds() / 3600)
