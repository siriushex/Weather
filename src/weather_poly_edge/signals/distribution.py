from __future__ import annotations

from datetime import UTC, datetime
import math
from zoneinfo import ZoneInfo

from weather_poly_edge.config import SETTINGS
from weather_poly_edge.models.types import (
    BucketSpec,
    CalibratedEventDistribution,
    DatasetRow,
    EventSpec,
    ForecastBundle,
    TemperatureUnit,
    TradeSignal,
)
from weather_poly_edge.settlement.parser import map_temperature_to_bucket
from weather_poly_edge.settlement.rounding import round_to_precision


def _convert_temperature(value: float, from_unit: TemperatureUnit, to_unit: TemperatureUnit) -> float:
    if from_unit == to_unit:
        return value
    if from_unit == TemperatureUnit.CELSIUS and to_unit == TemperatureUnit.FAHRENHEIT:
        return value * 9.0 / 5.0 + 32.0
    return (value - 32.0) * 5.0 / 9.0


def _round_for_settlement(value: float, precision: int) -> float:
    return round_to_precision(value, precision)


def _optional_float(value: float | None) -> float | None:
    if value is None:
        return None
    numeric = float(value)
    if math.isnan(numeric):
        return None
    return numeric


class ForecastEngine:
    def build_distribution(self, event_spec: EventSpec, bundle: ForecastBundle) -> CalibratedEventDistribution:
        samples: list[float] = []
        provider_means: list[float] = []
        for forecast in bundle.forecasts:
            provider_means.append(
                _convert_temperature(
                    forecast.high_mean,
                    forecast.unit,
                    event_spec.settlement_rule.unit,
                )
            )
            if forecast.sample_highs:
                samples.extend(
                    _convert_temperature(sample, forecast.unit, event_spec.settlement_rule.unit)
                    for sample in forecast.sample_highs
                )
        if not samples:
            samples = provider_means.copy()
        if not samples:
            raise ValueError(f"no samples available for event {event_spec.event_id}")

        observed_high_so_far = self._observed_high_so_far(bundle)
        if observed_high_so_far is not None:
            provider_means = [max(value, observed_high_so_far) for value in provider_means]
            samples = [max(sample, observed_high_so_far) for sample in samples]

        rounded_samples = [
            _round_for_settlement(sample, event_spec.settlement_rule.rounding_precision)
            for sample in samples
        ]
        counts = {bucket.market_id: 0 for bucket in event_spec.buckets}
        for sample in rounded_samples:
            bucket = map_temperature_to_bucket(sample, event_spec)
            if bucket is not None:
                counts[bucket.market_id] += 1

        total = sum(counts.values())
        raw_probs = {
            market_id: (count / total if total else 0.0) for market_id, count in counts.items()
        }

        disagreement = 0.0
        if len(provider_means) > 1:
            mean = sum(provider_means) / len(provider_means)
            variance = sum((item - mean) ** 2 for item in provider_means) / len(provider_means)
            disagreement = math.sqrt(variance)

        stale_penalty = 0.0
        latest_issue = max(f.issued_at for f in bundle.forecasts)
        age_hours = (datetime.now(UTC) - latest_issue).total_seconds() / 3600
        if age_hours > SETTINGS.forecast_hours_fresh:
            stale_penalty = min(0.35, (age_hours - SETTINGS.forecast_hours_fresh) * 0.01)

        sample_penalty = 0.25 if len(samples) < 5 else 0.10 if len(samples) < 15 else 0.0
        disagreement_penalty = min(0.35, disagreement * 0.03)
        uncertainty_haircut = min(0.49, stale_penalty + sample_penalty + disagreement_penalty)

        uniform_prob = 1.0 / len(event_spec.buckets)
        calibrated_probs = {
            market_id: (1 - uncertainty_haircut) * prob + uncertainty_haircut * uniform_prob
            for market_id, prob in raw_probs.items()
        }
        calibrated_total = sum(calibrated_probs.values())
        calibrated_probs = {
            market_id: prob / calibrated_total for market_id, prob in calibrated_probs.items()
        }

        return CalibratedEventDistribution(
            event_id=event_spec.event_id,
            generated_at=datetime.now(UTC),
            raw_bucket_probs=raw_probs,
            calibrated_bucket_probs=calibrated_probs,
            disagreement=disagreement,
            uncertainty_haircut=uncertainty_haircut,
        )

    @staticmethod
    def _observed_high_so_far(bundle: ForecastBundle) -> float | None:
        if not bundle.observations:
            return None
        timezone = ZoneInfo(bundle.local_timezone)
        now_local = datetime.now(timezone)
        if bundle.target_date != now_local.date():
            return None
        values = [
            _convert_temperature(observation.temperature, observation.unit, bundle.rule_unit)
            for observation in bundle.observations
            if observation.observed_at.astimezone(timezone).date() == bundle.target_date
        ]
        return max(values) if values else None

    def dataset_rows(
        self,
        event_spec: EventSpec,
        distribution: CalibratedEventDistribution,
        market_prices: dict[str, dict[str, float | None]],
        observed_temp_rounded: float | None = None,
    ) -> list[DatasetRow]:
        rows: list[DatasetRow] = []
        winning_bucket = (
            map_temperature_to_bucket(observed_temp_rounded, event_spec)
            if observed_temp_rounded is not None
            else None
        )
        for bucket in event_spec.buckets:
            prices = market_prices.get(bucket.market_id, {})
            rows.append(
                DatasetRow(
                    decision_ts=distribution.generated_at,
                    event_id=event_spec.event_id,
                    market_id=bucket.market_id,
                    station_code=event_spec.settlement_rule.station_code,
                    contract_date=event_spec.settlement_rule.contract_date,
                    horizon_hours=max(
                        (event_spec.end_time_utc - distribution.generated_at).total_seconds() / 3600,
                        0.0,
                    ),
                    bucket_label=bucket.group_title,
                    bucket_kind=bucket.bucket_kind,
                    lower_inclusive=bucket.lower_inclusive,
                    upper_inclusive=bucket.upper_inclusive,
                    model_prob_raw=distribution.raw_bucket_probs[bucket.market_id],
                    model_prob_calibrated=distribution.calibrated_bucket_probs[bucket.market_id],
                    market_prob=float(prices.get("yes_mid") or 0.0),
                    executable_yes_ask=_optional_float(prices.get("yes_ask")),
                    executable_no_ask=_optional_float(prices.get("no_ask")),
                    executable_yes_depth_price=_optional_float(prices.get("yes_depth_price")),
                    executable_no_depth_price=_optional_float(prices.get("no_depth_price")),
                    yes_fill_ratio=float(prices.get("yes_fill_ratio") or 0.0),
                    no_fill_ratio=float(prices.get("no_fill_ratio") or 0.0),
                    yes_depth_slippage_bps=float(prices.get("yes_depth_slippage_bps") or 0.0),
                    no_depth_slippage_bps=float(prices.get("no_depth_slippage_bps") or 0.0),
                    observed_temp_rounded=observed_temp_rounded,
                    outcome_yes=1 if winning_bucket and winning_bucket.market_id == bucket.market_id else 0
                    if observed_temp_rounded is not None
                    else None,
                    forecast_spread=distribution.disagreement,
                )
            )
        return rows


def candidate_signals(
    event_spec: EventSpec,
    distribution: CalibratedEventDistribution,
    executable_prices: dict[str, dict[str, float | None]],
) -> list[TradeSignal]:
    signals: list[TradeSignal] = []
    horizon_hours = max(
        (event_spec.end_time_utc - distribution.generated_at).total_seconds() / 3600,
        0.0,
    )
    confidence = max(SETTINGS.confidence_haircut_floor, 1.0 - distribution.uncertainty_haircut)
    residual_slippage = SETTINGS.slippage_bps_default / 10_000.0
    reference_notional = SETTINGS.max_event_exposure
    for bucket in event_spec.buckets:
        fair_yes = distribution.calibrated_bucket_probs[bucket.market_id]
        fair_no = 1.0 - fair_yes
        prices = executable_prices[bucket.market_id]
        yes_ask = _optional_float(prices.get("yes_ask"))
        no_ask = _optional_float(prices.get("no_ask"))
        yes_depth_price = _optional_float(prices.get("yes_depth_price"))
        no_depth_price = _optional_float(prices.get("no_depth_price"))
        yes_mid = _optional_float(prices.get("yes_mid")) or yes_ask or 0.0
        no_mid = _optional_float(prices.get("no_mid")) or no_ask or 0.0
        yes_fill_ratio = float(prices.get("yes_fill_ratio") or 0.0)
        no_fill_ratio = float(prices.get("no_fill_ratio") or 0.0)
        yes_depth_slippage_bps = float(prices.get("yes_depth_slippage_bps") or 0.0)
        no_depth_slippage_bps = float(prices.get("no_depth_slippage_bps") or 0.0)
        yes_available_notional = float(prices.get("yes_available_notional") or 0.0)
        no_available_notional = float(prices.get("no_available_notional") or 0.0)
        yes_effective = yes_depth_price or yes_ask
        no_effective = no_depth_price or no_ask

        if yes_effective is not None:
            raw_edge = fair_yes - float(yes_mid)
            net_edge = fair_yes - float(yes_effective) - residual_slippage
            risk_flags: list[str] = []
            if yes_fill_ratio and yes_fill_ratio < 1.0:
                risk_flags.append("partial_depth")
            if yes_depth_slippage_bps > SETTINGS.stress_slippage_bps:
                risk_flags.append("depth_stress_exceeded")
            if net_edge > SETTINGS.min_net_edge:
                signals.append(
                    TradeSignal(
                        event_id=event_spec.event_id,
                        market_id=bucket.market_id,
                        token_id=bucket.yes_token_id,
                        side="YES",
                        fair_probability=fair_yes,
                        market_probability=float(yes_mid),
                        executable_price=float(yes_effective),
                        raw_edge=raw_edge,
                        net_edge=net_edge,
                        confidence=confidence,
                        horizon_hours=horizon_hours,
                        station_code=event_spec.settlement_rule.station_code,
                        forecast_timestamp=distribution.generated_at,
                        rationale_summary=f"{bucket.group_title}: fair_yes={fair_yes:.3f}, exec={yes_effective:.3f}",
                        book_best_price=yes_ask,
                        available_notional=yes_available_notional,
                        fill_ratio=yes_fill_ratio or (1.0 if yes_ask is not None else 0.0),
                        depth_slippage_bps=yes_depth_slippage_bps,
                        reference_notional=reference_notional,
                        risk_flags=risk_flags,
                    )
                )

        if no_effective is not None:
            raw_edge = fair_no - float(no_mid)
            net_edge = fair_no - float(no_effective) - residual_slippage
            risk_flags = []
            if no_fill_ratio and no_fill_ratio < 1.0:
                risk_flags.append("partial_depth")
            if no_depth_slippage_bps > SETTINGS.stress_slippage_bps:
                risk_flags.append("depth_stress_exceeded")
            if net_edge > SETTINGS.min_net_edge:
                signals.append(
                    TradeSignal(
                        event_id=event_spec.event_id,
                        market_id=bucket.market_id,
                        token_id=bucket.no_token_id,
                        side="NO",
                        fair_probability=fair_no,
                        market_probability=float(no_mid),
                        executable_price=float(no_effective),
                        raw_edge=raw_edge,
                        net_edge=net_edge,
                        confidence=confidence,
                        horizon_hours=horizon_hours,
                        station_code=event_spec.settlement_rule.station_code,
                        forecast_timestamp=distribution.generated_at,
                        rationale_summary=f"{bucket.group_title}: fair_no={fair_no:.3f}, exec={no_effective:.3f}",
                        book_best_price=no_ask,
                        available_notional=no_available_notional,
                        fill_ratio=no_fill_ratio or (1.0 if no_ask is not None else 0.0),
                        depth_slippage_bps=no_depth_slippage_bps,
                        reference_notional=reference_notional,
                        risk_flags=risk_flags,
                    )
                )
    signals.sort(key=lambda item: item.net_edge, reverse=True)
    return signals
