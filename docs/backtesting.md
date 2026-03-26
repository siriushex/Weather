# Backtesting

## Rules

- Time-sliced walk-forward only.
- No future weather data, future prices, or finalized settlement information before decision time.
- Calibration trains only on prior rows.
- Execution prices come from depth-aware CLOB book estimates when raw books are available, with separate base and stress slippage overlays.

## Baselines

- Market-implied probability.
- Uncalibrated model probability.
- Calibrated model probability.

## Metrics

- Brier score
- Log loss
- Realized paper PnL under base slippage
- Realized paper PnL under stressed slippage
- Trade count
- YES/NO side mix
- Hit rate
- Max drawdown

## Current Limitation

- Historical forecast vintages accumulate as this stack runs. Deep retrospective forecast-vintage studies require a longer-lived snapshot archive.
