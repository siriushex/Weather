# Risk Controls

## Default Stance

- Live trading disabled by default.
- Only positive net-edge trades after depth-aware execution and slippage haircut are eligible.

## Exposure Limits

- Per event exposure cap
- Per station exposure cap
- Global exposure cap
- Max open orders/positions cap

## Circuit Breakers

- Daily realized loss cap
- Manual review queue growth
- Paper run failures
- Geoblock failure
- Missing explicit live flags

## Live Readiness Gates

- Minimum resolved event-day sample
- Calibration not worse than uncalibrated baseline
- Positive post-cost walk-forward PnL under both base and stress slippage assumptions
- Consecutive clean paper-run days
- Drawdown within configured cap
