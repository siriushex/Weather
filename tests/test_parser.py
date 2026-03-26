from __future__ import annotations

import json
from pathlib import Path

from weather_poly_edge.models.types import BucketKind, TemperatureUnit
from weather_poly_edge.settlement.parser import (
    classify_event,
    local_day_bounds,
    map_temperature_to_bucket,
    parse_event_spec,
)
from weather_poly_edge.settlement.rounding import round_to_precision


FIXTURES = Path(__file__).parent / "fixtures" / "polymarket"


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _minimal_event(
    *,
    event_id: str,
    slug: str,
    title: str,
    description: str,
    resolution_source: str | None,
) -> dict:
    return {
        "id": event_id,
        "slug": slug,
        "title": title,
        "description": description,
        "resolutionSource": resolution_source,
        "startDate": "2026-03-25T10:38:35.572343Z",
        "endDate": "2026-03-29T12:00:00Z",
        "liquidity": "1000",
        "volume": "100",
        "negRiskMarketID": "neg-risk-market",
        "markets": [
            {
                "id": "m1",
                "question": "Will the highest temperature in London be 13°C or below on March 29?",
                "slug": "sample-market",
                "groupItemTitle": "13°C or below",
                "groupItemThreshold": "0",
                "clobTokenIds": "[\"yes-token\",\"no-token\"]",
                "orderPriceMinTickSize": "0.01",
                "orderMinSize": "5",
                "bestBid": "0.10",
                "bestAsk": "0.12",
                "lastTradePrice": "0.11",
                "spread": "0.02",
            }
        ],
    }


def test_parse_austin_rule_and_buckets() -> None:
    event = parse_event_spec(_load("austin_event.json"), ("wunderground",))
    assert event.settlement_rule.station_code == "KAUS"
    assert event.settlement_rule.station_name == "Austin-Bergstrom International Airport Station"
    assert event.settlement_rule.unit == TemperatureUnit.FAHRENHEIT
    assert event.settlement_rule.local_timezone == "America/Chicago"
    assert event.settlement_rule.finalized_data_required is True
    assert event.buckets[0].bucket_kind == BucketKind.LTE
    assert event.buckets[1].bucket_kind == BucketKind.RANGE
    assert event.buckets[2].lower_inclusive == 76
    assert event.buckets[2].upper_inclusive == 77
    assert map_temperature_to_bucket(77.0, event).market_id == event.buckets[2].market_id


def test_parse_warsaw_rule_and_local_day_bounds() -> None:
    event = parse_event_spec(_load("warsaw_event.json"), ("wunderground",))
    assert event.settlement_rule.station_code == "EPWA"
    assert event.settlement_rule.unit == TemperatureUnit.CELSIUS
    assert event.settlement_rule.local_timezone == "Europe/Warsaw"
    start, end = local_day_bounds(event)
    assert start.tzinfo is not None
    assert end.tzinfo is not None
    assert start.date().isoformat() == "2026-03-29"
    assert map_temperature_to_bucket(8.0, event).group_title == "8°C"
    assert map_temperature_to_bucket(11.0, event).group_title == "10°C or higher"


def test_parse_supported_london_station_after_registry_extension() -> None:
    event = _minimal_event(
        event_id="london-1",
        slug="highest-temperature-in-london-on-march-29-2026",
        title="Highest temperature in London on March 29?",
        description=(
            "This market will resolve to the temperature range that contains the highest temperature "
            "recorded at the London City Airport Station in degrees Celsius on 29 Mar '26. "
            "The resolution source for this market will be information from Wunderground, "
            "available here: https://www.wunderground.com/history/daily/gb/london/EGLC. "
            "This market can not resolve to \"Yes\" until all data for this date has been finalized. "
            "The resolution source for this market measures temperatures to whole degrees Celsius (eg, 13°C)."
        ),
        resolution_source="https://www.wunderground.com/history/daily/gb/london/EGLC",
    )
    parsed = parse_event_spec(event, ("wunderground",))
    assert parsed.settlement_rule.station_code == "EGLC"
    assert parsed.settlement_rule.local_timezone == "Europe/London"


def test_classify_missing_resolution_source_uses_description_url_and_source_family() -> None:
    event = _minimal_event(
        event_id="telaviv-1",
        slug="highest-temperature-in-tel-aviv-on-march-29-2026",
        title="Highest temperature in Tel Aviv on March 29?",
        description=(
            "This market will resolve to the temperature range that contains the highest temperature "
            "recorded by NOAA at the Ben Gurion International Airport in degrees Celsius on 29 Mar '26. "
            "The resolution source for this market will be information from NOAA, specifically the highest "
            "reading under the \"Temp\" column on the specified date once information is finalized for all "
            "hours on that date, available here: https://www.weather.gov/wrh/timeseries?site=LLBG "
            "This market can not resolve to \"Yes\" until data for this date has been finalized. "
            "The resolution source for this market measures temperatures to whole degrees Celsius (eg, 9°C)."
        ),
        resolution_source=None,
    )
    classified = classify_event(event, ("wunderground",))
    assert classified.reason == "unsupported source family noaa"


def test_parse_noaa_station_when_source_family_is_enabled() -> None:
    event = _minimal_event(
        event_id="telaviv-2",
        slug="highest-temperature-in-tel-aviv-on-march-29-2026",
        title="Highest temperature in Tel Aviv on March 29?",
        description=(
            "This market will resolve to the temperature range that contains the highest temperature "
            "recorded by NOAA at the Ben Gurion International Airport in degrees Celsius on 29 Mar '26. "
            "The resolution source for this market will be information from NOAA, available here: "
            "https://www.weather.gov/wrh/timeseries?site=LLBG "
            "This market can not resolve to \"Yes\" until data for this date has been finalized. "
            "The resolution source for this market measures temperatures to whole degrees Celsius (eg, 9°C)."
        ),
        resolution_source=None,
    )
    parsed = parse_event_spec(event, ("wunderground", "noaa"))
    assert parsed.settlement_rule.source_family == "noaa"
    assert parsed.settlement_rule.station_code == "LLBG"
    assert parsed.settlement_rule.local_timezone == "Asia/Jerusalem"


def test_parse_hko_station_when_source_family_is_enabled() -> None:
    event = _minimal_event(
        event_id="hongkong-1",
        slug="highest-temperature-in-hong-kong-on-march-29-2026",
        title="Highest temperature in Hong Kong on March 29?",
        description=(
            "This market will resolve to the temperature range that contains the highest temperature "
            "recorded by the Hong Kong Observatory in degrees Celsius on 29 Mar '26. "
            "The resolution source for this market will be information from the Hong Kong Observatory, "
            "available here: https://www.weather.gov.hk/en/cis/climat.htm "
            "This market can not resolve to \"Yes\" until data for this date has been finalized. "
            "The resolution source for this market measures temperatures in Celsius to one decimal place (eg, 9.1°C)."
        ),
        resolution_source=None,
    )
    parsed = parse_event_spec(event, ("wunderground", "noaa", "hko"))
    assert parsed.settlement_rule.source_family == "hko"
    assert parsed.settlement_rule.station_code == "HKO"
    assert parsed.settlement_rule.rounding_precision == 1


def test_round_to_precision_supports_decimal_settlement() -> None:
    assert round_to_precision(9.04, 1) == 9.0
    assert round_to_precision(9.05, 1) == 9.1
