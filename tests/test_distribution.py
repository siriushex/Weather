from __future__ import annotations

import json
from pathlib import Path
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from weather_poly_edge.models.types import ForecastBundle, ObservationRecord, ProviderForecast, TemperatureUnit
from weather_poly_edge.settlement.parser import map_temperature_to_bucket, parse_event_spec
from weather_poly_edge.signals.distribution import ForecastEngine


FIXTURE = Path(__file__).parent / "fixtures" / "polymarket" / "austin_event.json"


def test_event_distribution_sums_to_one_and_maps_samples() -> None:
    event = parse_event_spec(json.loads(FIXTURE.read_text(encoding="utf-8")), ("wunderground",))
    engine = ForecastEngine()
    bundle = ForecastBundle(
        event_id=event.event_id,
        station_code=event.settlement_rule.station_code,
        target_date=date(2026, 3, 29),
        local_timezone=event.settlement_rule.local_timezone,
        rule_unit=TemperatureUnit.FAHRENHEIT,
        forecasts=[
            ProviderForecast(
                provider="synthetic_ensemble",
                issued_at=datetime.now(UTC),
                target_date=date(2026, 3, 29),
                station_code=event.settlement_rule.station_code,
                unit=TemperatureUnit.FAHRENHEIT,
                horizon_hours=18.0,
                high_mean=77.5,
                sample_highs=[76, 76, 77, 78, 79, 79],
            )
        ],
    )
    distribution = engine.build_distribution(event, bundle)
    total = sum(distribution.raw_bucket_probs.values())
    assert abs(total - 1.0) < 1e-9
    winning_prob = distribution.raw_bucket_probs[event.buckets[2].market_id]
    upper_prob = distribution.raw_bucket_probs[event.buckets[3].market_id]
    assert winning_prob == 0.5
    assert upper_prob == 0.5


def test_event_distribution_respects_same_day_observed_high() -> None:
    event = parse_event_spec(json.loads(FIXTURE.read_text(encoding="utf-8")), ("wunderground",))
    local_today = datetime.now(ZoneInfo(event.settlement_rule.local_timezone)).date()
    event = event.model_copy(
        update={
            "settlement_rule": event.settlement_rule.model_copy(update={"contract_date": local_today})
        }
    )
    engine = ForecastEngine()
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
                horizon_hours=2.0,
                high_mean=76.0,
                sample_highs=[75.0, 76.0, 77.0],
            )
        ],
        observations=[
            ObservationRecord(
                observed_at=datetime.now(UTC),
                station_code=event.settlement_rule.station_code,
                unit=TemperatureUnit.FAHRENHEIT,
                temperature=77.6,
                source_family="aviation_weather",
            )
        ],
    )
    distribution = engine.build_distribution(event, bundle)
    winning_bucket = map_temperature_to_bucket(78.0, event)
    assert winning_bucket is not None
    assert distribution.raw_bucket_probs[winning_bucket.market_id] == 1.0
