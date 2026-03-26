from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np
import pandas as pd

from weather_poly_edge.calibration.isotonic import BucketIsotonicCalibrator
from weather_poly_edge.config import SETTINGS


@dataclass(slots=True)
class WalkforwardResult:
    summary: dict[str, float]
    rows: pd.DataFrame


def _binary_log_loss(probs: np.ndarray, outcomes: np.ndarray) -> float:
    clipped = np.clip(probs, 1e-6, 1 - 1e-6)
    return float(-(outcomes * np.log(clipped) + (1 - outcomes) * np.log(1 - clipped)).mean())


def _optional_float(value: object) -> float | None:
    if value is None:
        return None
    numeric = float(value)
    if math.isnan(numeric):
        return None
    return numeric


def _side_price(row: pd.Series, side: str, slippage_bps: int) -> float | None:
    if side == "YES":
        base_price = _optional_float(row.get("executable_yes_depth_price"))
        if base_price is None:
            base_price = _optional_float(row.get("executable_yes_ask"))
    else:
        base_price = _optional_float(row.get("executable_no_depth_price"))
        if base_price is None:
            base_price = _optional_float(row.get("executable_no_ask"))
    if base_price is None:
        return None
    return min(0.999999, max(0.0, base_price + slippage_bps / 10_000.0))


def _trade_fields(row: pd.Series, probability_yes: float, slippage_bps: int) -> tuple[str | None, float, float]:
    yes_price = _side_price(row, "YES", slippage_bps)
    no_price = _side_price(row, "NO", slippage_bps)
    yes_edge = probability_yes - yes_price if yes_price is not None else -1.0
    no_edge = (1.0 - probability_yes) - no_price if no_price is not None else -1.0

    if yes_edge <= SETTINGS.min_net_edge and no_edge <= SETTINGS.min_net_edge:
        return None, 0.0, 0.0
    if yes_edge >= no_edge:
        return "YES", yes_price or 0.0, yes_edge
    return "NO", no_price or 0.0, no_edge


def _realized_trade_pnl(trade_side: str | None, trade_price: float, outcome_yes: float) -> float:
    if trade_side is None:
        return 0.0
    if trade_side == "YES":
        return (1.0 - trade_price) if outcome_yes == 1.0 else -trade_price
    return (1.0 - trade_price) if outcome_yes == 0.0 else -trade_price


def run_walkforward(dataset: pd.DataFrame) -> WalkforwardResult:
    resolved = dataset.dropna(subset=["outcome_yes"]).copy()
    if resolved.empty:
        return WalkforwardResult(
            summary={
                "resolved_rows": 0,
                "brier_uncalibrated": 0.0,
                "brier_calibrated": 0.0,
                "log_loss_uncalibrated": 0.0,
                "log_loss_calibrated": 0.0,
                "realized_pnl": 0.0,
                "realized_pnl_base": 0.0,
                "realized_pnl_stress": 0.0,
                "max_drawdown": 0.0,
                "max_drawdown_stress": 0.0,
            },
            rows=resolved,
        )

    resolved = resolved.sort_values("decision_ts").reset_index(drop=True)
    calibrated_predictions: list[float] = []
    for index, row in resolved.iterrows():
        train = resolved.iloc[:index]
        if len(train) >= SETTINGS.min_train_samples_for_calibration:
            calibrator = BucketIsotonicCalibrator()
            calibrator.fit(
                train["model_prob_raw"].tolist(),
                train["outcome_yes"].astype(int).tolist(),
            )
            calibrated_predictions.append(calibrator.predict(float(row["model_prob_raw"])))
        else:
            calibrated_predictions.append(float(row["model_prob_calibrated"]))

    resolved["walkforward_prob"] = calibrated_predictions
    outcomes = resolved["outcome_yes"].astype(float).to_numpy()
    probs_raw = resolved["model_prob_raw"].astype(float).to_numpy()
    probs_cal = resolved["walkforward_prob"].astype(float).to_numpy()

    base_trade_fields = resolved.apply(
        lambda row: _trade_fields(row, float(row["walkforward_prob"]), SETTINGS.base_slippage_bps),
        axis=1,
        result_type="expand",
    )
    base_trade_fields.columns = ["trade_side", "trade_price", "net_edge"]
    resolved = pd.concat([resolved, base_trade_fields], axis=1)
    resolved["trade"] = resolved["trade_side"].notna()
    resolved["realized_trade_pnl"] = resolved.apply(
        lambda row: _realized_trade_pnl(
            row["trade_side"],
            float(row["trade_price"]),
            float(row["outcome_yes"]),
        ),
        axis=1,
    )
    resolved["equity_curve"] = resolved["realized_trade_pnl"].cumsum()
    resolved["drawdown"] = resolved["equity_curve"] - resolved["equity_curve"].cummax()

    stress_trade_fields = resolved.apply(
        lambda row: _trade_fields(row, float(row["walkforward_prob"]), SETTINGS.stress_slippage_bps),
        axis=1,
        result_type="expand",
    )
    stress_trade_fields.columns = ["trade_side_stress", "trade_price_stress", "net_edge_stress"]
    resolved = pd.concat([resolved, stress_trade_fields], axis=1)
    resolved["trade_stress"] = resolved["trade_side_stress"].notna()
    resolved["realized_trade_pnl_stress"] = resolved.apply(
        lambda row: _realized_trade_pnl(
            row["trade_side_stress"],
            float(row["trade_price_stress"]),
            float(row["outcome_yes"]),
        ),
        axis=1,
    )
    resolved["equity_curve_stress"] = resolved["realized_trade_pnl_stress"].cumsum()
    resolved["drawdown_stress"] = (
        resolved["equity_curve_stress"] - resolved["equity_curve_stress"].cummax()
    )
    traded_rows = resolved.loc[resolved["trade"]].copy()
    winning_trades = (
        ((traded_rows["trade_side"] == "YES") & (traded_rows["outcome_yes"] == 1))
        | ((traded_rows["trade_side"] == "NO") & (traded_rows["outcome_yes"] == 0))
    ) if not traded_rows.empty else pd.Series(dtype=bool)

    summary = {
        "resolved_rows": float(len(resolved)),
        "brier_uncalibrated": float(((probs_raw - outcomes) ** 2).mean()),
        "brier_calibrated": float(((probs_cal - outcomes) ** 2).mean()),
        "log_loss_uncalibrated": _binary_log_loss(probs_raw, outcomes),
        "log_loss_calibrated": _binary_log_loss(probs_cal, outcomes),
        "realized_pnl": float(resolved["realized_trade_pnl"].sum()),
        "realized_pnl_base": float(resolved["realized_trade_pnl"].sum()),
        "realized_pnl_stress": float(resolved["realized_trade_pnl_stress"].sum()),
        "max_drawdown": float(resolved["drawdown"].min()),
        "max_drawdown_stress": float(resolved["drawdown_stress"].min()),
        "trade_count": float(resolved["trade"].sum()),
        "trade_count_stress": float(resolved["trade_stress"].sum()),
        "trade_count_yes": float((resolved["trade_side"] == "YES").sum()),
        "trade_count_no": float((resolved["trade_side"] == "NO").sum()),
        "avg_yes_fill_ratio": float(resolved["yes_fill_ratio"].fillna(0.0).mean()),
        "avg_no_fill_ratio": float(resolved["no_fill_ratio"].fillna(0.0).mean()),
        "hit_rate": float(winning_trades.mean()) if not traded_rows.empty else 0.0,
    }
    return WalkforwardResult(summary=summary, rows=resolved)
