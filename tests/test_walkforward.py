from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pandas as pd

from weather_poly_edge.backtest.walkforward import run_walkforward


def test_walkforward_produces_depth_aware_metrics_and_side_selection() -> None:
    base = datetime(2026, 1, 1, tzinfo=UTC)
    rows = []
    for idx in range(40):
        prob = 0.75 if idx % 2 == 0 else 0.20
        outcome = 1 if idx % 2 == 0 else 0
        rows.append(
            {
                "decision_ts": base + timedelta(days=idx),
                "event_id": f"event-{idx // 2}",
                "market_id": f"market-{idx}",
                "station_code": "KAUS",
                "contract_date": (base + timedelta(days=idx)).date(),
                "horizon_hours": 12.0,
                "bucket_label": "test",
                "bucket_kind": "exact",
                "lower_inclusive": 1,
                "upper_inclusive": 1,
                "model_prob_raw": prob,
                "model_prob_calibrated": prob,
                "market_prob": 0.5,
                "executable_yes_ask": 0.45,
                "executable_no_ask": 0.25,
                "executable_yes_depth_price": 0.46,
                "executable_no_depth_price": 0.26,
                "yes_fill_ratio": 1.0,
                "no_fill_ratio": 1.0,
                "yes_depth_slippage_bps": 20.0,
                "no_depth_slippage_bps": 15.0,
                "observed_temp_rounded": 1,
                "outcome_yes": outcome,
                "station_mean_error": 0.0,
                "forecast_spread": 0.1,
            }
        )

    result = run_walkforward(pd.DataFrame(rows))

    assert result.summary["resolved_rows"] == 40.0
    assert "realized_pnl_base" in result.summary
    assert "realized_pnl_stress" in result.summary
    assert result.summary["trade_count_yes"] > 0
    assert result.summary["trade_count_no"] > 0
    assert len(result.rows) == 40
