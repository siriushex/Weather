from __future__ import annotations

import json
from pathlib import Path
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from weather_poly_edge.models.types import (
    CalibratedEventDistribution,
    ForecastBundle,
    ObservationRecord,
    ProviderForecast,
    TemperatureUnit,
)
from weather_poly_edge.reporting.daily_forecasts import build_location_forecast_row
from weather_poly_edge.settlement.parser import map_temperature_to_bucket, parse_event_spec
from weather_poly_edge.storage.runtime import RuntimeStore


FIXTURE = Path(__file__).parent / "fixtures" / "polymarket" / "austin_event.json"


def test_build_location_forecast_row_uses_observed_high_so_far_for_same_day() -> None:
    event = parse_event_spec(json.loads(FIXTURE.read_text(encoding="utf-8")), ("wunderground",))
    local_today = datetime.now(ZoneInfo(event.settlement_rule.local_timezone)).date()
    event = event.model_copy(
        update={
            "settlement_rule": event.settlement_rule.model_copy(update={"contract_date": local_today})
        }
    )
    observed_at = datetime.now(ZoneInfo(event.settlement_rule.local_timezone)).astimezone(UTC)
    bundle = ForecastBundle(
        event_id=event.event_id,
        station_code=event.settlement_rule.station_code,
        target_date=local_today,
        local_timezone=event.settlement_rule.local_timezone,
        rule_unit=TemperatureUnit.FAHRENHEIT,
        forecasts=[
            ProviderForecast(
                provider="synthetic_ensemble",
                issued_at=datetime.now(UTC),
                target_date=local_today,
                station_code=event.settlement_rule.station_code,
                unit=TemperatureUnit.FAHRENHEIT,
                horizon_hours=3.0,
                high_mean=76.2,
                sample_highs=[75.0, 76.0, 77.0],
            )
        ],
        observations=[
            ObservationRecord(
                observed_at=observed_at,
                station_code=event.settlement_rule.station_code,
                unit=TemperatureUnit.FAHRENHEIT,
                temperature=77.6,
                source_family="aviation_weather",
            )
        ],
    )
    distribution = CalibratedEventDistribution(
        event_id=event.event_id,
        generated_at=datetime.now(UTC),
        raw_bucket_probs={bucket.market_id: 0.0 for bucket in event.buckets},
        calibrated_bucket_probs={
            bucket.market_id: (0.7 if bucket.market_id == event.buckets[2].market_id else 0.1)
            for bucket in event.buckets
        },
        disagreement=0.5,
        uncertainty_haircut=0.1,
    )

    row = build_location_forecast_row(event, bundle, distribution)

    assert row["observed_high_so_far"] == 77.6
    assert row["forecast_point_settlement"] == 78.0
    winning_bucket = map_temperature_to_bucket(78.0, event)
    assert winning_bucket is not None
    assert row["top_bucket_market_id"] == winning_bucket.market_id


def test_runtime_store_replaces_daily_location_forecasts_for_same_date(tmp_path) -> None:
    store = RuntimeStore(str(tmp_path / "runtime.db"))
    row = {
        "generated_at": "2026-03-26T07:00:00Z",
        "contract_date": "2026-03-26",
        "event_id": "1",
        "slug": "austin-mar-26",
        "city_name": "Austin",
        "station_code": "KAUS",
        "source_family": "wunderground",
        "local_timezone": "America/Chicago",
        "unit": "F",
        "rounding_precision": 0,
        "liquidity": 123.0,
        "volume": 456.0,
        "local_now": "2026-03-26T02:00:00-05:00",
        "observed_high_so_far": 75.0,
        "forecast_point_raw": 76.4,
        "forecast_point_settlement": 76.0,
        "top_temp_probability": 0.35,
        "top_bucket_label": "76F",
        "top_bucket_probability": 0.42,
        "top_bucket_market_id": "m1",
        "provider_count": 5,
        "sample_count": 31,
        "exact_temp_distribution_json": "[]",
        "rationale": "test",
    }

    store.replace_daily_location_forecasts(datetime(2026, 3, 26, tzinfo=UTC).date(), [row])
    store.replace_daily_location_forecasts(
        datetime(2026, 3, 26, tzinfo=UTC).date(),
        [row | {"event_id": "2", "slug": "miami-mar-26", "city_name": "Miami"}],
    )

    with store.connect() as connection:
        saved = connection.execute(
            "SELECT contract_date, event_id, city_name FROM daily_location_forecasts"
        ).fetchall()

    assert len(saved) == 1
    assert saved[0]["contract_date"] == "2026-03-26"
    assert saved[0]["event_id"] == "2"
