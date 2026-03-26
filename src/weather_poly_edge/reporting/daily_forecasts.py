from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, date, datetime
import json
from zoneinfo import ZoneInfo

from weather_poly_edge.config import SETTINGS
from weather_poly_edge.markets.gamma import GammaClient
from weather_poly_edge.models.types import EventSpec, ForecastBundle, TemperatureUnit
from weather_poly_edge.settlement.parser import map_temperature_to_bucket
from weather_poly_edge.settlement.rounding import round_to_precision
from weather_poly_edge.signals.distribution import ForecastEngine
from weather_poly_edge.storage.files import append_parquet, read_json, write_json
from weather_poly_edge.storage.runtime import RuntimeStore
from weather_poly_edge.weather.aviation_weather import AviationWeatherClient
from weather_poly_edge.weather.open_meteo import OpenMeteoClient


def _convert_temperature(value: float, from_unit: TemperatureUnit, to_unit: TemperatureUnit) -> float:
    if from_unit == to_unit:
        return value
    if from_unit == TemperatureUnit.CELSIUS and to_unit == TemperatureUnit.FAHRENHEIT:
        return value * 9.0 / 5.0 + 32.0
    return (value - 32.0) * 5.0 / 9.0


def _observed_high_so_far(bundle: ForecastBundle) -> float | None:
    if not bundle.observations:
        return None
    now_local = datetime.now(ZoneInfo(bundle.local_timezone))
    if bundle.target_date != now_local.date():
        return None
    matching = [
        _convert_temperature(observation.temperature, observation.unit, bundle.rule_unit)
        for observation in bundle.observations
        if observation.observed_at.astimezone(ZoneInfo(bundle.local_timezone)).date() == bundle.target_date
    ]
    if not matching:
        return None
    return max(matching)


def _forecast_samples(bundle: ForecastBundle) -> list[float]:
    samples: list[float] = []
    for forecast in bundle.forecasts:
        if forecast.sample_highs:
            samples.extend(
                _convert_temperature(sample, forecast.unit, bundle.rule_unit)
                for sample in forecast.sample_highs
            )
        else:
            samples.append(
                _convert_temperature(forecast.high_mean, forecast.unit, bundle.rule_unit)
            )
    return samples


def _provider_points(bundle: ForecastBundle) -> list[float]:
    return [
        _convert_temperature(forecast.high_mean, forecast.unit, bundle.rule_unit)
        for forecast in bundle.forecasts
    ]


def build_location_forecast_row(
    event_spec: EventSpec,
    bundle: ForecastBundle,
    distribution,
) -> dict[str, object]:
    now_local = datetime.now(ZoneInfo(event_spec.settlement_rule.local_timezone))
    observed_high = _observed_high_so_far(bundle)
    same_local_day = bundle.target_date == now_local.date()
    if same_local_day:
        exact_samples = _provider_points(bundle)
        if not exact_samples:
            exact_samples = _forecast_samples(bundle)
        if observed_high is not None:
            exact_samples = [max(sample, observed_high) for sample in exact_samples] + [observed_high]
    else:
        exact_samples = _forecast_samples(bundle)
        if observed_high is not None:
            exact_samples = [max(sample, observed_high) for sample in exact_samples]
    if not exact_samples:
        raise ValueError(f"no forecast samples for {event_spec.event_id}")

    rounded_samples = [
        round_to_precision(sample, event_spec.settlement_rule.rounding_precision)
        for sample in exact_samples
    ]
    counts = Counter(rounded_samples)
    ranked_temps = sorted(
        counts.items(),
        key=lambda item: (-item[1], abs(item[0] - (sum(exact_samples) / len(exact_samples))), -item[0]),
    )
    forecast_point_settlement = ranked_temps[0][0]
    forecast_point_raw = sum(exact_samples) / len(exact_samples)
    top_temp_probability = ranked_temps[0][1] / len(rounded_samples)

    bucket_counter: Counter[str] = Counter()
    for sample in rounded_samples:
        bucket = map_temperature_to_bucket(sample, event_spec)
        if bucket is not None:
            bucket_counter[bucket.market_id] += 1
    if bucket_counter:
        top_bucket_market_id, top_bucket_count = max(
            bucket_counter.items(),
            key=lambda item: (item[1], item[0]),
        )
        top_bucket_probability = top_bucket_count / len(rounded_samples)
    else:
        top_bucket_market_id, top_bucket_probability = max(
            distribution.calibrated_bucket_probs.items(),
            key=lambda item: item[1],
        )
    top_bucket = next(bucket for bucket in event_spec.buckets if bucket.market_id == top_bucket_market_id)

    exact_temp_distribution = [
        {
            "temperature": temperature,
            "probability": count / len(rounded_samples),
        }
        for temperature, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    ]
    rationale_bits = [
        f"providers={len(bundle.forecasts)}",
        f"samples={len(exact_samples)}",
        f"top_temp={forecast_point_settlement}",
        f"top_temp_prob={top_temp_probability:.3f}",
        f"top_bucket={top_bucket.group_title}",
        f"top_bucket_prob={top_bucket_probability:.3f}",
    ]
    if observed_high is not None:
        rationale_bits.append(f"observed_high_so_far={observed_high:.1f}")

    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "contract_date": event_spec.settlement_rule.contract_date.isoformat(),
        "event_id": event_spec.event_id,
        "slug": event_spec.slug,
        "city_name": event_spec.settlement_rule.city_name,
        "station_code": event_spec.settlement_rule.station_code,
        "source_family": event_spec.settlement_rule.source_family,
        "local_timezone": event_spec.settlement_rule.local_timezone,
        "unit": event_spec.settlement_rule.unit.value,
        "rounding_precision": event_spec.settlement_rule.rounding_precision,
        "liquidity": event_spec.liquidity,
        "volume": event_spec.volume,
        "local_now": now_local.isoformat(),
        "observed_high_so_far": observed_high,
        "forecast_point_raw": round(forecast_point_raw, 4),
        "forecast_point_settlement": forecast_point_settlement,
        "top_temp_probability": round(top_temp_probability, 6),
        "top_bucket_label": top_bucket.group_title,
        "top_bucket_probability": round(float(top_bucket_probability), 6),
        "top_bucket_market_id": top_bucket.market_id,
        "provider_count": len(bundle.forecasts),
        "sample_count": len(exact_samples),
        "exact_temp_distribution_json": json.dumps(exact_temp_distribution, ensure_ascii=False),
        "rationale": "; ".join(rationale_bits),
    }


def export_date_forecasts(
    contract_date: date,
    *,
    top_n: int | None = None,
    refresh_discovery: bool = True,
) -> tuple[list[dict[str, object]], str]:
    gamma = GammaClient()
    forecasts = OpenMeteoClient()
    observations = AviationWeatherClient()
    engine = ForecastEngine()
    runtime = RuntimeStore()

    if refresh_discovery:
        validated, review, raw_events = gamma.discover_temperature_events()
        gamma.persist_discovery(validated, review, raw_events)
    else:
        validated = [
            EventSpec.model_validate(item)
            for item in read_json(SETTINGS.processed_dir / "validated_events.json")
        ]

    same_day = [
        event_spec
        for event_spec in validated
        if event_spec.settlement_rule.contract_date == contract_date
    ]
    same_day.sort(key=lambda event_spec: event_spec.liquidity, reverse=True)
    if top_n is not None:
        same_day = same_day[:top_n]

    def _build_row(event_spec: EventSpec) -> dict[str, object]:
        bundle = forecasts.fetch_bundle(event_spec)
        bundle = observations.attach_recent_observations(bundle, event_spec)
        distribution = engine.build_distribution(event_spec, bundle)
        return build_location_forecast_row(event_spec, bundle, distribution)

    rows: list[dict[str, object]] = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = {pool.submit(_build_row, event_spec): event_spec for event_spec in same_day}
        for future in as_completed(futures):
            rows.append(future.result())

    rows.sort(key=lambda row: float(row["liquidity"]), reverse=True)

    filename = f"date_forecasts_{contract_date.isoformat()}"
    del runtime
    return rows, filename


def persist_date_forecasts(contract_date: date, rows: list[dict[str, object]], filename: str) -> dict[str, str]:
    runtime = RuntimeStore()
    runtime.replace_daily_location_forecasts(contract_date, rows)

    json_path = SETTINGS.reports_dir / f"{filename}.json"
    parquet_path = SETTINGS.reports_dir / f"{filename}.parquet"
    write_json(json_path, rows)
    if parquet_path.exists():
        parquet_path.unlink()
    append_parquet(parquet_path, rows)
    return {
        "json_path": str(json_path),
        "parquet_path": str(parquet_path),
        "db_path": runtime.db_path,
    }
