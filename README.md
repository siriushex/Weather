# Weather/Polymarket Edge Stack

Research-grade, settlement-aligned forecasting and execution stack for Polymarket daily highest-temperature markets.

## Scope

- Polymarket temperature markets only
- Validated subset only: station, source URL, unit, rounding precision, and local-day boundary must all be proven from market rules
- Current supported settlement source families: `wunderground`, `noaa`, `hko`
- Headless/CLI-first workflow
- Paper trading by default; live trading disabled unless explicit readiness gates and env flags pass

## Quick Start

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
```

Run the main workflow:

```bash
discover_markets
backfill_market_data
backfill_weather_data
build_dataset
run_walkforward
report_eval
export_date_forecasts --contract-date 2026-03-26
run_paper --once
check_live_readiness
```

Run tests:

```bash
pytest
```

Optional heavier market-data capture:

```bash
backfill_market_data --include-history
```

Use an alternate artifact directory for smoke runs:

```bash
WEATHER_POLY_EDGE_DATA_DIR=data_smoke \
WEATHER_POLY_EDGE_RUNTIME_DB=data_smoke/runtime/runtime.db \
discover_markets
```

## Layout

- `src/weather_poly_edge/`: package code
- `docs/`: strategy, audit, data model, backtesting, and risk-control docs
- `artifacts/date_forecasts/`: tracked forecast snapshots exported from live runs
- `tests/`: parser, contracts, forecast, backtest, and execution tests
- `scripts/`: thin wrappers around the CLI commands
- `configs/default.toml`: default runtime configuration

## Notes

- This repo does not claim durable edge or guaranteed profitability.
- `run_paper` prefers fresh cached discovery/weather/market snapshots when they exist; stale caches are ignored and it falls back to live fetches.
- Backtests and paper execution now use depth-aware execution estimates from raw CLOB books instead of relying only on top-of-book asks.
- Live readiness requires positive post-cost walk-forward PnL under both base and stressed slippage assumptions, not just a single optimistic PnL line.
- `export_date_forecasts --contract-date YYYY-MM-DD` writes current settlement-aligned point forecasts for all active locations on that contract date into `reports/` and `runtime.db`.
- For the current local contract day, date forecasts use same-day nowcast logic: observed station high so far plus remaining hourly provider consensus, not a blind daily max.
- `run_live` stays blocked until readiness gates pass and live env flags are explicitly enabled.
- If walk-forward and paper evidence stay weak, use the stack as research infrastructure only.
