# Repo Audit

## Adopt

- `alteregoeth-ai/weatherbot`: airport/station alignment and EV filtering.
- `suislanchez/polymarket-kalshi-weather-bot`: ensemble probability framing, Brier tracking, paper trading.
- `yangyuan-zhen/PolyWeather`: blending discipline, TAF as confirmation, rollout gating.
- `aheck3/nyc-temperature-forecasting-polymarket`: rolling one-step validation and simple baselines.
- `gtg7784/dr-manhattan-ts`: market discovery and orderbook scaffolding ideas.

## Reject

- Regex or LLM market classification as core alpha logic.
- Stop-loss/trailing-stop logic for weather contracts without settlement-aware EV justification.
- Monolithic mixed-strategy repos that couple unrelated alpha sources.
- UI, payments, Telegram, or product shell work before calibration and execution safety.

## Notes

- `solship/Polymarket-Weather-Trading-Bot` was not retrievable during audit, so this repo does not depend on it.

