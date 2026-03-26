from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime
import uuid

import pandas as pd

from weather_poly_edge.config import SETTINGS
from weather_poly_edge.execution.risk import size_signal
from weather_poly_edge.markets.clob import ClobReadClient
from weather_poly_edge.markets.gamma import GammaClient
from weather_poly_edge.models.types import CalibratedEventDistribution, EventSpec, TradeSignal
from weather_poly_edge.settlement.parser import map_temperature_to_bucket
from weather_poly_edge.settlement.rounding import round_to_precision
from weather_poly_edge.signals.distribution import ForecastEngine, candidate_signals
from weather_poly_edge.storage.files import read_json
from weather_poly_edge.storage.runtime import RuntimeStore
from weather_poly_edge.weather.aviation_weather import AviationWeatherClient
from weather_poly_edge.weather.open_meteo import OpenMeteoClient


class PaperTrader:
    def __init__(self) -> None:
        self.gamma = GammaClient()
        self.clob = ClobReadClient()
        self.forecasts = OpenMeteoClient()
        self.observations = AviationWeatherClient()
        self.engine = ForecastEngine()
        self.runtime = RuntimeStore()

    def run_once(self) -> dict[str, int]:
        run_id = uuid.uuid4().hex
        self.runtime.start_run(run_id)

        filled = 0
        skipped = 0
        settled = 0

        try:
            cached_validated = self._load_cached_validated_events()
            cached_review_count = self._cached_manual_review_count()
            if cached_validated:
                validated = cached_validated
                review_count = cached_review_count
            else:
                validated, review, _ = self.gamma.discover_temperature_events()
                review_count = len(review)
            if review_count:
                self.runtime.record_alert(
                    "manual_review_events",
                    f"{review_count} events require manual review",
                )

            for event_spec in validated:
                settled += self._maybe_settle_event(event_spec)

            signal_candidates = self._generate_cached_signals(validated)
            if not signal_candidates:
                signal_candidates = []
                with ThreadPoolExecutor(max_workers=4) as pool:
                    futures = {
                        pool.submit(self._generate_event_signals, event_spec): event_spec
                        for event_spec in validated
                    }
                    for future in as_completed(futures):
                        event_spec = futures[future]
                        try:
                            signal_candidates.extend(future.result())
                        except Exception as exc:  # noqa: BLE001
                            skipped += len(event_spec.buckets)
                            self.runtime.record_alert(
                                "paper_event_failure",
                                f"{event_spec.event_id}: {exc}",
                            )

            for signal in sorted(signal_candidates, key=lambda item: item.net_edge, reverse=True):
                notional, flags = size_signal(signal, self.runtime)
                signal = signal.model_copy(update={"risk_flags": flags, "suggested_notional": notional})
                if notional <= 0:
                    skipped += 1
                    self.runtime.record_order(
                        run_id,
                        signal,
                        notional=0.0,
                        status="skipped",
                        reason=",".join(flags) if flags else "risk_filter",
                    )
                    continue
                executable_signal, fill_reason, filled_notional = self._apply_depth_execution(signal, notional)
                if executable_signal is None or filled_notional <= 0:
                    skipped += 1
                    self.runtime.record_order(
                        run_id,
                        signal,
                        notional=0.0,
                        status="skipped",
                        reason=fill_reason,
                    )
                    continue
                self.runtime.record_order(
                    run_id,
                    executable_signal,
                    notional=filled_notional,
                    status="filled",
                )
                filled += 1

            self.runtime.finish_run(run_id, "ok", f"filled={filled}, skipped={skipped}, settled={settled}")
            return {"filled": filled, "skipped": skipped, "settled": settled}
        except Exception as exc:  # noqa: BLE001
            self.runtime.record_alert("paper_run_failure", str(exc))
            self.runtime.finish_run(run_id, "failed", str(exc))
            raise

    def _load_cached_validated_events(self) -> list[EventSpec]:
        path = SETTINGS.processed_dir / "validated_events.json"
        if not path.exists():
            return []
        return [EventSpec.model_validate(item) for item in read_json(path)]

    def _cached_manual_review_count(self) -> int:
        path = SETTINGS.processed_dir / "manual_review_events.json"
        if not path.exists():
            return 0
        return len(read_json(path))

    def _generate_cached_signals(self, validated: list[EventSpec]):
        market_path = SETTINGS.processed_dir / "market_snapshots.parquet"
        if not market_path.exists():
            return []
        market_df = pd.read_parquet(market_path)
        signal_candidates = []
        now = datetime.now(UTC)
        for event_spec in validated:
            raw_weather_path = SETTINGS.raw_dir / "weather_data" / f"{event_spec.event_id}.json"
            if not raw_weather_path.exists():
                continue
            payload = read_json(raw_weather_path)
            distribution = CalibratedEventDistribution.model_validate(payload["distribution"])
            forecast_age_hours = (now - distribution.generated_at).total_seconds() / 3600
            if forecast_age_hours > SETTINGS.forecast_hours_fresh:
                continue
            latest_market_rows = (
                market_df[market_df["event_id"] == event_spec.event_id]
                .sort_values("captured_at")
                .groupby("market_id")
                .tail(1)
            )
            if latest_market_rows.empty:
                continue
            latest_market_ts = pd.to_datetime(latest_market_rows["captured_at"]).max()
            if latest_market_ts.tzinfo is None:
                latest_market_ts = latest_market_ts.tz_localize(UTC)
            else:
                latest_market_ts = latest_market_ts.tz_convert(UTC)
            market_age_hours = (now - latest_market_ts.to_pydatetime()).total_seconds() / 3600
            if market_age_hours > SETTINGS.forecast_hours_fresh:
                continue
            prices = {}
            raw_market_path = SETTINGS.raw_dir / "market_data" / f"{event_spec.event_id}.json"
            raw_market_payload = read_json(raw_market_path) if raw_market_path.exists() else {}
            raw_books = raw_market_payload.get("books", {}) if isinstance(raw_market_payload, dict) else {}
            for _, market_row in latest_market_rows.iterrows():
                market_id = str(market_row["market_id"])
                book_payload = raw_books.get(market_id, {})
                yes_book = book_payload.get("yes", {})
                no_book = book_payload.get("no", {})
                yes_depth = self.clob.estimate_buy_execution(yes_book, SETTINGS.max_event_exposure)
                no_depth = self.clob.estimate_buy_execution(no_book, SETTINGS.max_event_exposure)
                prices[str(market_row["market_id"])] = {
                    "yes_ask": market_row["yes_best_ask"],
                    "yes_mid": market_row["yes_mid"],
                    "no_ask": market_row["no_best_ask"],
                    "no_mid": market_row["no_mid"],
                    "yes_depth_price": yes_depth.average_price or market_row.get("yes_depth_price"),
                    "yes_fill_ratio": yes_depth.fill_ratio or market_row.get("yes_depth_fill_ratio"),
                    "yes_depth_slippage_bps": yes_depth.price_impact_bps or market_row.get("yes_depth_slippage_bps"),
                    "yes_available_notional": yes_depth.filled_notional or market_row.get("yes_available_notional"),
                    "no_depth_price": no_depth.average_price or market_row.get("no_depth_price"),
                    "no_fill_ratio": no_depth.fill_ratio or market_row.get("no_depth_fill_ratio"),
                    "no_depth_slippage_bps": no_depth.price_impact_bps or market_row.get("no_depth_slippage_bps"),
                    "no_available_notional": no_depth.filled_notional or market_row.get("no_available_notional"),
                }
            signal_candidates.extend(candidate_signals(event_spec, distribution, prices))
        return signal_candidates

    def _generate_event_signals(self, event_spec: EventSpec):
        bundle = self.forecasts.fetch_bundle(event_spec)
        bundle = self.observations.attach_recent_observations(bundle, event_spec)
        distribution = self.engine.build_distribution(event_spec, bundle)

        prices = {}
        for bucket in event_spec.buckets:
            yes_book = self.clob.get_order_book(bucket.yes_token_id)
            no_book = self.clob.get_order_book(bucket.no_token_id)
            yes_depth = self.clob.estimate_buy_execution(yes_book, SETTINGS.max_event_exposure)
            no_depth = self.clob.estimate_buy_execution(no_book, SETTINGS.max_event_exposure)
            prices[bucket.market_id] = {
                "yes_ask": self.clob.best_ask(yes_book),
                "yes_mid": self.clob.midpoint(yes_book),
                "no_ask": self.clob.best_ask(no_book),
                "no_mid": self.clob.midpoint(no_book),
                "yes_depth_price": yes_depth.average_price,
                "yes_fill_ratio": yes_depth.fill_ratio,
                "yes_depth_slippage_bps": yes_depth.price_impact_bps,
                "yes_available_notional": yes_depth.filled_notional,
                "no_depth_price": no_depth.average_price,
                "no_fill_ratio": no_depth.fill_ratio,
                "no_depth_slippage_bps": no_depth.price_impact_bps,
                "no_available_notional": no_depth.filled_notional,
            }
        return candidate_signals(event_spec, distribution, prices)

    def _book_for_signal(self, signal: TradeSignal) -> dict:
        raw_market_path = SETTINGS.raw_dir / "market_data" / f"{signal.event_id}.json"
        if raw_market_path.exists():
            payload = read_json(raw_market_path)
            books = payload.get("books", {}) if isinstance(payload, dict) else {}
            market_books = books.get(signal.market_id, {})
            book = market_books.get("yes" if signal.side == "YES" else "no")
            if isinstance(book, dict):
                return book
        return self.clob.get_order_book(signal.token_id)

    def _apply_depth_execution(
        self,
        signal: TradeSignal,
        requested_notional: float,
    ) -> tuple[TradeSignal | None, str, float]:
        book = self._book_for_signal(signal)
        estimate = self.clob.estimate_buy_execution(book, requested_notional)
        if estimate.filled_notional <= 0 or estimate.average_price is None:
            return None, "no_book_liquidity", 0.0

        effective_price = min(0.999, estimate.average_price + SETTINGS.slippage_bps_default / 10_000.0)
        net_edge = signal.fair_probability - effective_price
        risk_flags = list(signal.risk_flags)
        if estimate.fill_ratio < 1.0:
            risk_flags.append("partial_fill_depth")
        if estimate.price_impact_bps > SETTINGS.stress_slippage_bps:
            risk_flags.append("depth_stress_exceeded")
        adjusted = signal.model_copy(
            update={
                "executable_price": effective_price,
                "net_edge": net_edge,
                "book_best_price": estimate.best_price,
                "available_notional": estimate.filled_notional,
                "fill_ratio": estimate.fill_ratio,
                "depth_slippage_bps": estimate.price_impact_bps,
                "reference_notional": requested_notional,
                "risk_flags": risk_flags,
                "rationale_summary": f"{signal.rationale_summary}; avg_fill={effective_price:.3f}; fill_ratio={estimate.fill_ratio:.2f}",
            }
        )
        if adjusted.net_edge <= 0:
            return None, "edge_removed_after_depth", 0.0
        return adjusted, "filled", round(estimate.filled_notional, 2)

    def _maybe_settle_event(self, event_spec: EventSpec) -> int:
        now_local = datetime.now().astimezone()
        contract_date = event_spec.settlement_rule.contract_date
        if contract_date >= now_local.date():
            return 0
        realized = self.observations.fetch_daily_high(event_spec)
        if realized is None:
            return 0
        rounded = round_to_precision(realized, event_spec.settlement_rule.rounding_precision)
        winning_bucket = map_temperature_to_bucket(rounded, event_spec)
        if winning_bucket is None:
            return 0
        for bucket in event_spec.buckets:
            yes_realized = 1.0 if bucket.market_id == winning_bucket.market_id else 0.0
            no_realized = 1.0 - yes_realized
            self.runtime.close_position(bucket.market_id, bucket.yes_token_id, realized_price=yes_realized)
            self.runtime.close_position(bucket.market_id, bucket.no_token_id, realized_price=no_realized)
        return 1
