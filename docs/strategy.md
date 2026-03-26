# Strategy

## Objective

- Optimize out-of-sample expected value, calibration quality, and risk-adjusted PnL.
- Reject raw win-rate optimization when it worsens EV, drawdown, or slippage-adjusted returns.

## Core Design

- Discovery is rule-first: every event must parse exact station, source URL, unit, rounding rule, and contract date from Gamma rule text.
- Forecasting is event-level, not bucket-isolated: provider forecasts become a settlement-aligned PMF over mutually exclusive temperature buckets.
- Trading is gated: paper first, live only if readiness checks, geoblock, and explicit env flags all pass.

## Current v1 Limits

- Only daily highest-temperature Polymarket markets.
- Only validated subset of events where station code resolves through the local registry.
- Realized outcomes currently use AviationWeather station observations as a fallback aligned to the same airport/station; this is close to settlement mechanics but not a guaranteed byte-for-byte reproduction of Wunderground finalized data.

