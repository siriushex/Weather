from __future__ import annotations

from datetime import datetime
import json
import re
from zoneinfo import ZoneInfo

from weather_poly_edge.models.types import (
    BucketKind,
    BucketSpec,
    EventSpec,
    ManualReviewEvent,
    RoundingMode,
    SettlementRule,
    TemperatureUnit,
)
from weather_poly_edge.settlement.registry import resolve_station_info


EVENT_SLUG_PATTERN = re.compile(
    r"highest-temperature-in-(?P<city_slug>.+)-on-(?P<month>[a-z]+)-(?P<day>\d{1,2})-(?P<year>\d{4})"
)
WUNDERGROUND_STATION_PATTERN = re.compile(
    r"recorded at the (?P<station>.+?) in degrees (?P<unit>Fahrenheit|Celsius)",
    re.IGNORECASE,
)
NOAA_STATION_PATTERN = re.compile(
    r"recorded by NOAA at the (?P<station>.+?) in degrees (?P<unit>Fahrenheit|Celsius)",
    re.IGNORECASE,
)
OBSERVATORY_PATTERN = re.compile(
    r"recorded by the (?P<station>Hong Kong Observatory) in degrees (?P<unit>Celsius|Fahrenheit)",
    re.IGNORECASE,
)
WHOLE_ROUNDING_PATTERN = re.compile(
    r"measures temperatures(?: in)? (?P<unit>Fahrenheit|Celsius) to whole degrees|"
    r"measures temperatures to whole degrees (?P<unit_alt>Fahrenheit|Celsius)",
    re.IGNORECASE,
)
DECIMAL_ROUNDING_PATTERN = re.compile(
    r"measures temperatures(?: in)? (?P<unit>Fahrenheit|Celsius) to one decimal place",
    re.IGNORECASE,
)
FINALIZED_PATTERN = re.compile(r"finalized", re.IGNORECASE)
SOURCE_CODE_PATTERN = re.compile(r"/([A-Z]{4})/?$")
NOAA_SOURCE_CODE_PATTERN = re.compile(r"[?&]site=([A-Z0-9]{4})", re.IGNORECASE)
SOURCE_URL_PATTERN = re.compile(r"available here:\s*(https?://[^\s]+)", re.IGNORECASE)
TITLE_CITY_PATTERN = re.compile(r"Highest temperature in (?P<city>.+?) on ", re.IGNORECASE)

LTE_PATTERN = re.compile(r"be (?P<high>-?\d+(?:\.\d+)?)°[CF] or below", re.IGNORECASE)
GTE_PATTERN = re.compile(r"be (?P<low>-?\d+(?:\.\d+)?)°[CF] or higher", re.IGNORECASE)
EXACT_PATTERN = re.compile(r"be (?P<value>-?\d+(?:\.\d+)?)°[CF](?: on |\\?)", re.IGNORECASE)
RANGE_PATTERN = re.compile(
    r"be between (?P<low>-?\d+(?:\.\d+)?)-(?P<high>-?\d+(?:\.\d+)?)°[CF]",
    re.IGNORECASE,
)

MONTH_LOOKUP = {
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
}


def _parse_contract_date(slug: str) -> datetime:
    match = EVENT_SLUG_PATTERN.search(slug)
    if not match:
        raise ValueError(f"unsupported event slug format: {slug}")
    month = MONTH_LOOKUP[match.group("month")]
    return datetime(
        int(match.group("year")),
        month,
        int(match.group("day")),
    )


def _extract_source_url(raw_event: dict) -> str:
    source = raw_event.get("resolutionSource")
    if source:
        return str(source)
    description = raw_event.get("description", "")
    match = SOURCE_URL_PATTERN.search(description)
    if not match:
        raise ValueError("resolution source URL missing")
    return match.group(1).rstrip(".,)")


def _classify_source_family(source_url: str) -> str:
    lowered = source_url.lower()
    if "wunderground.com" in lowered:
        return "wunderground"
    if "weather.gov.hk" in lowered:
        return "hko"
    if "weather.gov/" in lowered:
        return "noaa"
    return "unknown"


def _parse_station_name_and_unit(description: str) -> tuple[str, TemperatureUnit]:
    station_match = (
        WUNDERGROUND_STATION_PATTERN.search(description)
        or NOAA_STATION_PATTERN.search(description)
        or OBSERVATORY_PATTERN.search(description)
    )
    if not station_match:
        raise ValueError("station and unit not found in description")
    station_name = station_match.group("station").strip()
    unit = (
        TemperatureUnit.FAHRENHEIT
        if station_match.group("unit").lower() == "fahrenheit"
        else TemperatureUnit.CELSIUS
    )
    return station_name, unit


def _extract_station_code(source_url: str, source_family: str) -> str:
    if source_family == "wunderground":
        source_match = SOURCE_CODE_PATTERN.search(source_url)
        if not source_match:
            raise ValueError("station code missing from resolution source URL")
        return source_match.group(1)
    if source_family == "noaa":
        source_match = NOAA_SOURCE_CODE_PATTERN.search(source_url)
        if not source_match:
            raise ValueError("station code missing from NOAA resolution source URL")
        return source_match.group(1).upper()
    if source_family == "hko":
        return "HKO"
    raise ValueError(f"unsupported source family {source_family}")


def _parse_rounding(description: str, unit: TemperatureUnit) -> tuple[RoundingMode, int]:
    decimal_match = DECIMAL_ROUNDING_PATTERN.search(description)
    if decimal_match:
        rounding_unit = decimal_match.group("unit").lower()
        expected = "fahrenheit" if unit == TemperatureUnit.FAHRENHEIT else "celsius"
        if rounding_unit != expected:
            raise ValueError("unit mismatch between station clause and rounding clause")
        return RoundingMode.DECIMAL, 1

    whole_match = WHOLE_ROUNDING_PATTERN.search(description)
    if whole_match:
        rounding_unit = (whole_match.group("unit") or whole_match.group("unit_alt")).lower()
        expected = "fahrenheit" if unit == TemperatureUnit.FAHRENHEIT else "celsius"
        if rounding_unit != expected:
            raise ValueError("unit mismatch between station clause and rounding clause")
        return RoundingMode.WHOLE_DEGREE, 0

    raise ValueError("rounding rule missing")


def _parse_bucket(market: dict) -> BucketSpec:
    question = market["question"]
    kind: BucketKind
    low: float | None = None
    high: float | None = None

    if match := RANGE_PATTERN.search(question):
        kind = BucketKind.RANGE
        low = float(match.group("low"))
        high = float(match.group("high"))
    elif match := LTE_PATTERN.search(question):
        kind = BucketKind.LTE
        high = float(match.group("high"))
    elif match := GTE_PATTERN.search(question):
        kind = BucketKind.GTE
        low = float(match.group("low"))
    elif match := EXACT_PATTERN.search(question):
        kind = BucketKind.EXACT
        low = float(match.group("value"))
        high = low
    else:
        raise ValueError(f"unsupported bucket question: {question}")

    token_ids = json.loads(market["clobTokenIds"])
    if len(token_ids) != 2:
        raise ValueError(f"expected yes/no token ids for market {market['id']}")

    return BucketSpec(
        market_id=str(market["id"]),
        slug=market["slug"],
        question=question,
        group_title=market.get("groupItemTitle") or question,
        bucket_kind=kind,
        lower_inclusive=low,
        upper_inclusive=high,
        threshold_index=int(market["groupItemThreshold"])
        if market.get("groupItemThreshold") is not None
        else None,
        yes_token_id=str(token_ids[0]),
        no_token_id=str(token_ids[1]),
        tick_size=float(market["orderPriceMinTickSize"]),
        min_order_size=float(market["orderMinSize"]),
        best_bid=float(market["bestBid"]) if market.get("bestBid") not in (None, "") else None,
        best_ask=float(market["bestAsk"]) if market.get("bestAsk") not in (None, "") else None,
        last_trade_price=float(market["lastTradePrice"])
        if market.get("lastTradePrice") not in (None, "")
        else None,
        spread=float(market["spread"]) if market.get("spread") not in (None, "") else None,
    )


def parse_event_spec(raw_event: dict, supported_source_families: tuple[str, ...]) -> EventSpec:
    contract_dt = _parse_contract_date(raw_event["slug"])
    source_url = _extract_source_url(raw_event)
    source_family = _classify_source_family(source_url)
    station_name, unit = _parse_station_name_and_unit(raw_event["description"])
    rounding_mode, rounding_precision = _parse_rounding(raw_event["description"], unit)
    if source_family not in supported_source_families:
        raise ValueError(f"unsupported source family {source_family}")
    station_code = _extract_station_code(source_url, source_family)
    station_info = resolve_station_info(station_code)
    if station_info is None:
        raise ValueError(f"unsupported station code {station_code}")

    title_match = TITLE_CITY_PATTERN.search(raw_event["title"])
    city_name = title_match.group("city").strip() if title_match else station_info.city_name

    buckets = [_parse_bucket(market) for market in raw_event["markets"]]
    buckets.sort(
        key=lambda bucket: (
            bucket.lower_inclusive if bucket.lower_inclusive is not None else float("-inf"),
            bucket.upper_inclusive if bucket.upper_inclusive is not None else float("inf"),
        )
    )

    return EventSpec(
        event_id=str(raw_event["id"]),
        slug=raw_event["slug"],
        title=raw_event["title"],
        description=raw_event["description"],
        resolution_source=source_url,
        start_time_utc=datetime.fromisoformat(raw_event["startDate"].replace("Z", "+00:00")),
        end_time_utc=datetime.fromisoformat(raw_event["endDate"].replace("Z", "+00:00")),
        liquidity=float(raw_event["liquidity"]),
        volume=float(raw_event["volume"]),
        neg_risk_market_id=raw_event.get("negRiskMarketID"),
        settlement_rule=SettlementRule(
            contract_date=contract_dt.date(),
            station_name=station_name,
            station_code=station_code,
            city_name=city_name,
            source_url=source_url,
            source_family=source_family,
            unit=unit,
            rounding_mode=rounding_mode,
            rounding_precision=rounding_precision,
            local_timezone=station_info.timezone,
            finalized_data_required=bool(FINALIZED_PATTERN.search(raw_event["description"])),
            parser_confidence=1.0,
        ),
        buckets=buckets,
    )


def classify_event(
    raw_event: dict, supported_source_families: tuple[str, ...]
) -> EventSpec | ManualReviewEvent:
    try:
        return parse_event_spec(raw_event, supported_source_families)
    except Exception as exc:  # noqa: BLE001
        return ManualReviewEvent(
            event_id=str(raw_event.get("id", "")),
            slug=raw_event.get("slug", ""),
            title=raw_event.get("title", ""),
            reason=str(exc),
        )


def map_temperature_to_bucket(temperature: float, event_spec: EventSpec) -> BucketSpec | None:
    for bucket in event_spec.buckets:
        if bucket.bucket_kind == BucketKind.LTE and bucket.upper_inclusive is not None:
            if temperature <= bucket.upper_inclusive:
                return bucket
        elif bucket.bucket_kind == BucketKind.GTE and bucket.lower_inclusive is not None:
            if temperature >= bucket.lower_inclusive:
                return bucket
        elif (
            bucket.bucket_kind == BucketKind.EXACT
            and bucket.lower_inclusive is not None
            and temperature == bucket.lower_inclusive
        ):
            return bucket
        elif (
            bucket.bucket_kind == BucketKind.RANGE
            and bucket.lower_inclusive is not None
            and bucket.upper_inclusive is not None
            and bucket.lower_inclusive <= temperature <= bucket.upper_inclusive
        ):
            return bucket
    return None


def local_day_bounds(event_spec: EventSpec) -> tuple[datetime, datetime]:
    tz = ZoneInfo(event_spec.settlement_rule.local_timezone)
    local_start = datetime.combine(
        event_spec.settlement_rule.contract_date,
        datetime.min.time(),
        tzinfo=tz,
    )
    local_end = datetime.combine(
        event_spec.settlement_rule.contract_date,
        datetime.max.time().replace(microsecond=0),
        tzinfo=tz,
    )
    return local_start, local_end
