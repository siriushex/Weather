from __future__ import annotations

from datetime import date, datetime
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl


class TemperatureUnit(str, Enum):
    CELSIUS = "C"
    FAHRENHEIT = "F"


class RoundingMode(str, Enum):
    WHOLE_DEGREE = "whole_degree"
    DECIMAL = "decimal"
    EXACT = "exact"


class BucketKind(str, Enum):
    LTE = "lte"
    EXACT = "exact"
    RANGE = "range"
    GTE = "gte"


class SettlementRule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    contract_date: date
    station_name: str
    station_code: str
    city_name: str
    source_url: HttpUrl
    source_family: str
    unit: TemperatureUnit
    rounding_mode: RoundingMode
    rounding_precision: int
    local_timezone: str
    finalized_data_required: bool
    variable: Literal["daily_high"] = "daily_high"
    parser_confidence: float = Field(ge=0.0, le=1.0)


class BucketSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    market_id: str
    slug: str
    question: str
    group_title: str
    bucket_kind: BucketKind
    lower_inclusive: float | None = None
    upper_inclusive: float | None = None
    threshold_index: int | None = None
    yes_token_id: str
    no_token_id: str
    tick_size: float
    min_order_size: float
    best_bid: float | None = None
    best_ask: float | None = None
    last_trade_price: float | None = None
    spread: float | None = None


class EventSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str
    slug: str
    title: str
    description: str
    resolution_source: HttpUrl
    start_time_utc: datetime
    end_time_utc: datetime
    liquidity: float
    volume: float
    neg_risk_market_id: str | None = None
    settlement_rule: SettlementRule
    buckets: list[BucketSpec]


class ManualReviewEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str
    slug: str
    title: str
    reason: str


class ProviderForecast(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: str
    issued_at: datetime
    target_date: date
    station_code: str
    unit: TemperatureUnit
    horizon_hours: float
    high_mean: float
    sample_highs: list[float] = Field(default_factory=list)


class ObservationRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    observed_at: datetime
    station_code: str
    unit: TemperatureUnit
    temperature: float
    source_family: str


class ForecastBundle(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str
    station_code: str
    target_date: date
    local_timezone: str
    rule_unit: TemperatureUnit
    forecasts: list[ProviderForecast]
    observations: list[ObservationRecord] = Field(default_factory=list)


class CalibratedEventDistribution(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str
    generated_at: datetime
    raw_bucket_probs: dict[str, float]
    calibrated_bucket_probs: dict[str, float]
    disagreement: float
    uncertainty_haircut: float


class ExecutionEstimate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    requested_notional: float
    filled_notional: float
    filled_shares: float
    average_price: float | None = None
    best_price: float | None = None
    worst_price: float | None = None
    fill_ratio: float = Field(ge=0.0, le=1.0)
    levels_used: int = 0
    price_impact_bps: float = 0.0


class TradeSignal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str
    market_id: str
    token_id: str
    side: Literal["YES", "NO"]
    fair_probability: float
    market_probability: float
    executable_price: float
    raw_edge: float
    net_edge: float
    confidence: float
    horizon_hours: float
    station_code: str
    forecast_timestamp: datetime
    rationale_summary: str
    book_best_price: float | None = None
    available_notional: float = 0.0
    fill_ratio: float = 1.0
    depth_slippage_bps: float = 0.0
    reference_notional: float = 0.0
    risk_flags: list[str] = Field(default_factory=list)
    suggested_notional: float = 0.0


class DatasetRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision_ts: datetime
    event_id: str
    market_id: str
    station_code: str
    contract_date: date
    horizon_hours: float
    bucket_label: str
    bucket_kind: BucketKind
    lower_inclusive: float | None = None
    upper_inclusive: float | None = None
    model_prob_raw: float
    model_prob_calibrated: float
    market_prob: float
    executable_yes_ask: float | None = None
    executable_no_ask: float | None = None
    executable_yes_depth_price: float | None = None
    executable_no_depth_price: float | None = None
    yes_fill_ratio: float = 0.0
    no_fill_ratio: float = 0.0
    yes_depth_slippage_bps: float = 0.0
    no_depth_slippage_bps: float = 0.0
    observed_temp_rounded: float | None = None
    outcome_yes: int | None = None
    station_mean_error: float = 0.0
    forecast_spread: float = 0.0


class ReadinessReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    generated_at: datetime
    checks: dict[str, bool]
    details: dict[str, str]
    ready_for_live: bool
