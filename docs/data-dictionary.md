# Data Dictionary

## `processed/validated_events.json`

- Parsed, trade-eligible event specs.
- Includes settlement rule, station metadata, bucket definitions, token IDs, tick sizes, and min order sizes.

## `processed/manual_review_events.json`

- Temperature events discovered from Gamma that failed parser proof requirements.

## `processed/market_snapshots.parquet`

- Per-bucket market microstructure snapshot at capture time.
- Contains best bid/ask, midpoint, last price, and depth-aware execution estimates for both YES and NO tokens.

## `processed/forecast_snapshots.parquet`

- Provider forecast snapshots aligned to contract date and station.

## `processed/observation_snapshots.parquet`

- Station observations from AviationWeather used for alignment and fallback realized highs.

## `processed/distribution_snapshots.parquet`

- Event-level PMFs after uncertainty haircut.

## `processed/dataset.parquet`

- Modeling and backtest table with one row per bucket decision point.
- Includes depth-aware executable prices, fill ratios, and depth slippage fields.

## `reports/date_forecasts_YYYY-MM-DD.json`

- Settlement-aligned location forecasts for a specific contract date.
- One row per active validated weather event on that date.
- Includes point forecast, observed high so far when available, top exact-temperature probability, and top bucket probability.

## `artifacts/date_forecasts/date_forecasts_YYYY-MM-DD.json`

- Git-tracked snapshot copied from `reports/` when a specific export should be versioned in the repository.

## `runtime.db.daily_location_forecasts`

- SQLite mirror of `date_forecasts_YYYY-MM-DD.json`.
- Replaced idempotently per contract date on each export run.
