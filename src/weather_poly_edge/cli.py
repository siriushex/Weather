from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, date, datetime
from pathlib import Path
import json
from typing import Any

import pandas as pd
import typer
from rich.console import Console
from rich.table import Table

from weather_poly_edge.backtest.walkforward import run_walkforward
from weather_poly_edge.config import SETTINGS
from weather_poly_edge.execution.live import LiveTrader
from weather_poly_edge.execution.paper import PaperTrader
from weather_poly_edge.markets.clob import ClobReadClient
from weather_poly_edge.markets.gamma import GammaClient
from weather_poly_edge.reporting.daily_forecasts import export_date_forecasts, persist_date_forecasts
from weather_poly_edge.reporting.eval import build_readiness_report, write_evaluation_report
from weather_poly_edge.signals.distribution import ForecastEngine
from weather_poly_edge.settlement.rounding import round_to_precision
from weather_poly_edge.storage.files import append_parquet, read_json, write_json, write_models_json
from weather_poly_edge.weather.aviation_weather import AviationWeatherClient
from weather_poly_edge.weather.open_meteo import OpenMeteoClient

app = typer.Typer(add_completion=False, help="Weather/Polymarket edge stack")
console = Console()


def _load_validated_events() -> list[dict]:
    path = SETTINGS.processed_dir / "validated_events.json"
    if not path.exists():
        raise typer.BadParameter("validated_events.json not found. Run discover_markets first.")
    return read_json(path)


def _backfill_market_event(event: dict[str, Any], include_history: bool) -> tuple[str, dict[str, Any], list[dict[str, Any]]]:
    clob = ClobReadClient()
    captured_at = datetime.now(UTC).isoformat()
    event_payload: dict[str, Any] = {
        "event_id": event["event_id"],
        "captured_at": captured_at,
        "books": {},
        "history": {},
    }
    rows: list[dict[str, Any]] = []

    for bucket in event["buckets"]:
        yes_book = clob.get_order_book(bucket["yes_token_id"])
        no_book = clob.get_order_book(bucket["no_token_id"])
        yes_depth = clob.estimate_buy_execution(yes_book, SETTINGS.max_event_exposure)
        no_depth = clob.estimate_buy_execution(no_book, SETTINGS.max_event_exposure)
        yes_history = {"history": []}
        no_history = {"history": []}
        if include_history:
            yes_history = clob.get_price_history(bucket["yes_token_id"])
            no_history = clob.get_price_history(bucket["no_token_id"])
        event_payload["books"][bucket["market_id"]] = {"yes": yes_book, "no": no_book}
        event_payload["history"][bucket["market_id"]] = {"yes": yes_history, "no": no_history}
        rows.append(
            {
                "captured_at": captured_at,
                "event_id": event["event_id"],
                "market_id": bucket["market_id"],
                "station_code": event["settlement_rule"]["station_code"],
                "yes_best_bid": clob.best_bid(yes_book) if not yes_book.get("not_found") else bucket.get("best_bid"),
                "yes_best_ask": clob.best_ask(yes_book) if not yes_book.get("not_found") else bucket.get("best_ask"),
                "yes_mid": clob.midpoint(yes_book) if not yes_book.get("not_found") else bucket.get("last_trade_price"),
                "no_best_bid": clob.best_bid(no_book),
                "no_best_ask": clob.best_ask(no_book),
                "no_mid": clob.midpoint(no_book),
                "yes_depth_price": yes_depth.average_price,
                "yes_depth_fill_ratio": yes_depth.fill_ratio,
                "yes_depth_slippage_bps": yes_depth.price_impact_bps,
                "yes_available_notional": yes_depth.filled_notional,
                "no_depth_price": no_depth.average_price,
                "no_depth_fill_ratio": no_depth.fill_ratio,
                "no_depth_slippage_bps": no_depth.price_impact_bps,
                "no_available_notional": no_depth.filled_notional,
                "yes_last_price": (
                    yes_history.get("history", [{}])[-1].get("p")
                    if yes_history.get("history")
                    else bucket.get("last_trade_price")
                ),
                "no_last_price": (
                    no_history.get("history", [{}])[-1].get("p")
                    if no_history.get("history")
                    else None
                ),
            }
        )

    return str(event["event_id"]), event_payload, rows


def _backfill_weather_event(event_dict: dict[str, Any]) -> tuple[str, dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    forecasts = OpenMeteoClient()
    observations = AviationWeatherClient()
    engine = ForecastEngine()

    from weather_poly_edge.models.types import EventSpec

    event_spec = EventSpec.model_validate(event_dict)
    bundle = forecasts.fetch_bundle(event_spec)
    bundle = observations.attach_recent_observations(bundle, event_spec)
    distribution = engine.build_distribution(event_spec, bundle)
    forecast_rows = [forecast.model_dump(mode="json") | {"event_id": event_spec.event_id} for forecast in bundle.forecasts]
    observation_rows = [observation.model_dump(mode="json") | {"event_id": event_spec.event_id} for observation in bundle.observations]
    distribution_row = distribution.model_dump(mode="json")
    payload = {
        "bundle": bundle.model_dump(mode="json"),
        "distribution": distribution_row,
    }
    return event_spec.event_id, payload, forecast_rows, observation_rows, distribution_row


@app.command("discover-markets")
def discover_markets() -> None:
    gamma = GammaClient()
    validated, review, raw_events = gamma.discover_temperature_events()
    gamma.persist_discovery(validated, review, raw_events)

    table = Table(title="Market Discovery")
    table.add_column("Type")
    table.add_column("Count", justify="right")
    table.add_row("Validated", str(len(validated)))
    table.add_row("Manual review", str(len(review)))
    console.print(table)


@app.command("backfill-market-data")
def backfill_market_data(
    include_history: bool = typer.Option(
        False,
        "--include-history",
        help="Fetch CLOB price history in addition to order books.",
    ),
) -> None:
    validated = _load_validated_events()
    rows: list[dict] = []
    errors: list[dict[str, str]] = []
    raw_dir = SETTINGS.raw_dir / "market_data"
    raw_dir.mkdir(parents=True, exist_ok=True)

    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [pool.submit(_backfill_market_event, event, include_history) for event in validated]
        for future in as_completed(futures):
            try:
                event_id, event_payload, event_rows = future.result()
            except Exception as exc:  # noqa: BLE001
                errors.append({"stage": "market", "error": str(exc)})
                continue
            write_json(raw_dir / f"{event_id}.json", event_payload)
            rows.extend(event_rows)

    append_parquet(SETTINGS.processed_dir / "market_snapshots.parquet", rows)
    if errors:
        write_json(raw_dir / "_errors.json", errors)
    console.print(f"Saved market snapshots for {len(rows)} markets. Errors: {len(errors)}")


@app.command("backfill-weather-data")
def backfill_weather_data() -> None:
    validated = _load_validated_events()
    forecast_rows: list[dict] = []
    observation_rows: list[dict] = []
    distribution_rows: list[dict] = []
    errors: list[dict[str, str]] = []

    raw_dir = SETTINGS.raw_dir / "weather_data"
    raw_dir.mkdir(parents=True, exist_ok=True)

    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(_backfill_weather_event, event_dict) for event_dict in validated]
        for future in as_completed(futures):
            try:
                event_id, payload, event_forecasts, event_observations, distribution_row = future.result()
            except Exception as exc:  # noqa: BLE001
                errors.append({"stage": "weather", "error": str(exc)})
                continue
            write_json(raw_dir / f"{event_id}.json", payload)
            forecast_rows.extend(event_forecasts)
            observation_rows.extend(event_observations)
            distribution_rows.append(distribution_row)

    if forecast_rows:
        append_parquet(SETTINGS.processed_dir / "forecast_snapshots.parquet", forecast_rows)
    if observation_rows:
        append_parquet(SETTINGS.processed_dir / "observation_snapshots.parquet", observation_rows)
    if distribution_rows:
        append_parquet(SETTINGS.processed_dir / "distribution_snapshots.parquet", distribution_rows)
    if errors:
        write_json(raw_dir / "_errors.json", errors)
    console.print(
        f"Saved weather snapshots for {len(distribution_rows)} events. Errors: {len(errors)}"
    )


@app.command("build-dataset")
def build_dataset() -> None:
    from weather_poly_edge.models.types import EventSpec

    engine = ForecastEngine()
    observations = AviationWeatherClient()
    market_path = SETTINGS.processed_dir / "market_snapshots.parquet"
    if not market_path.exists():
        raise typer.BadParameter("market_snapshots.parquet not found. Run backfill_market_data first.")

    validated = [EventSpec.model_validate(item) for item in _load_validated_events()]
    market_df = pd.read_parquet(market_path)

    rows: list[dict] = []
    for event_spec in validated:
        raw_weather_path = SETTINGS.raw_dir / "weather_data" / f"{event_spec.event_id}.json"
        if not raw_weather_path.exists():
            continue
        weather_payload = read_json(raw_weather_path)
        distribution_payload = weather_payload["distribution"]
        market_prices = {}
        latest_market_rows = (
            market_df[market_df["event_id"] == event_spec.event_id]
            .sort_values("captured_at")
            .groupby("market_id")
            .tail(1)
        )
        for _, market_row in latest_market_rows.iterrows():
            market_prices[str(market_row["market_id"])] = {
                "yes_ask": market_row["yes_best_ask"],
                "yes_mid": market_row["yes_mid"],
                "no_ask": market_row["no_best_ask"],
                "no_mid": market_row["no_mid"],
                "yes_depth_price": market_row.get("yes_depth_price"),
                "yes_fill_ratio": market_row.get("yes_depth_fill_ratio"),
                "yes_depth_slippage_bps": market_row.get("yes_depth_slippage_bps"),
                "yes_available_notional": market_row.get("yes_available_notional"),
                "no_depth_price": market_row.get("no_depth_price"),
                "no_fill_ratio": market_row.get("no_depth_fill_ratio"),
                "no_depth_slippage_bps": market_row.get("no_depth_slippage_bps"),
                "no_available_notional": market_row.get("no_available_notional"),
            }

        observed_temp = observations.fetch_daily_high(event_spec)
        observed_rounded = (
            round_to_precision(observed_temp, event_spec.settlement_rule.rounding_precision)
            if observed_temp is not None
            else None
        )
        from weather_poly_edge.models.types import CalibratedEventDistribution

        distribution_model = CalibratedEventDistribution.model_validate(distribution_payload)
        event_rows = engine.dataset_rows(
            event_spec,
            distribution_model,
            market_prices,
            observed_rounded,
        )
        rows.extend([row.model_dump(mode="json") for row in event_rows])

    if not rows:
        raise typer.BadParameter("no dataset rows were built; collect market/weather snapshots first.")
    append_parquet(SETTINGS.processed_dir / "dataset.parquet", rows)
    console.print(f"Saved dataset rows: {len(rows)}")


@app.command("run-walkforward")
def run_walkforward_command() -> None:
    dataset_path = SETTINGS.processed_dir / "dataset.parquet"
    if not dataset_path.exists():
        raise typer.BadParameter("dataset.parquet not found. Run build_dataset first.")
    dataset = pd.read_parquet(dataset_path)
    result = run_walkforward(dataset)
    write_evaluation_report(result.summary, result.rows)
    console.print(result.summary)


@app.command("report-eval")
def report_eval() -> None:
    summary_path = SETTINGS.reports_dir / "evaluation_summary.json"
    if not summary_path.exists():
        raise typer.BadParameter("evaluation_summary.json not found. Run run_walkforward first.")
    summary = read_json(summary_path)
    table = Table(title="Evaluation Summary")
    table.add_column("Metric")
    table.add_column("Value", justify="right")
    for key, value in summary.items():
        table.add_row(str(key), str(value))
    console.print(table)


@app.command("export-date-forecasts")
def export_date_forecasts_command(
    contract_date: str = typer.Option(..., "--contract-date", help="Contract date in YYYY-MM-DD."),
    top_n: int | None = typer.Option(None, "--top-n", help="Optional liquidity-ranked cap."),
    use_cached_discovery: bool = typer.Option(
        False,
        "--use-cached-discovery",
        help="Use cached validated_events.json instead of refreshing Gamma discovery.",
    ),
) -> None:
    parsed_date = date.fromisoformat(contract_date)
    rows, filename = export_date_forecasts(
        parsed_date,
        top_n=top_n,
        refresh_discovery=not use_cached_discovery,
    )
    paths = persist_date_forecasts(parsed_date, rows, filename)

    table = Table(title=f"Date Forecasts {contract_date}")
    table.add_column("City")
    table.add_column("Station")
    table.add_column("Forecast", justify="right")
    table.add_column("Unit")
    table.add_column("Top Bucket")
    table.add_column("Bucket Prob", justify="right")
    for row in rows[:15]:
        table.add_row(
            str(row["city_name"]),
            str(row["station_code"]),
            str(row["forecast_point_settlement"]),
            str(row["unit"]),
            str(row["top_bucket_label"]),
            f"{float(row['top_bucket_probability']):.3f}",
        )
    console.print(table)
    console.print(paths)


@app.command("run-paper")
def run_paper(once: bool = typer.Option(True, "--once", help="Run a single paper scan.")) -> None:
    trader = PaperTrader()
    if once:
        console.print(trader.run_once())
    else:
        raise typer.BadParameter("continuous mode is not implemented in this MVP")


@app.command("check-live-readiness")
def check_live_readiness() -> None:
    report = build_readiness_report()
    write_json(SETTINGS.reports_dir / "live_readiness.json", report.model_dump(mode="json"))
    console.print(report.model_dump(mode="json"))


@app.command("run-live")
def run_live(once: bool = typer.Option(True, "--once", help="Run a single live cycle.")) -> None:
    if not once:
        raise typer.BadParameter("continuous live mode is not implemented in this MVP")
    trader = LiveTrader()
    console.print(trader.run_once())


def discover_markets_entry() -> None:
    discover_markets()


def backfill_market_data_entry() -> None:
    backfill_market_data()


def backfill_weather_data_entry() -> None:
    backfill_weather_data()


def build_dataset_entry() -> None:
    build_dataset()


def run_walkforward_entry() -> None:
    run_walkforward_command()


def report_eval_entry() -> None:
    report_eval()


def run_paper_entry() -> None:
    run_paper()


def check_live_readiness_entry() -> None:
    check_live_readiness()


def run_live_entry() -> None:
    run_live()


def export_date_forecasts_entry() -> None:
    export_date_forecasts_command()


if __name__ == "__main__":
    app()
