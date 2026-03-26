from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import httpx
import pandas as pd

from weather_poly_edge.config import SETTINGS
from weather_poly_edge.models.types import ReadinessReport
from weather_poly_edge.storage.files import read_json, write_json
from weather_poly_edge.storage.runtime import RuntimeStore


def write_evaluation_report(summary: dict[str, float], rows: pd.DataFrame, output_dir: Path | None = None) -> Path:
    target_dir = output_dir or SETTINGS.reports_dir
    target_dir.mkdir(parents=True, exist_ok=True)
    summary_path = target_dir / "evaluation_summary.json"
    write_json(summary_path, summary)
    rows.to_parquet(target_dir / "evaluation_rows.parquet", index=False)
    return summary_path


def fetch_geoblock_status() -> dict[str, object]:
    response = httpx.get("https://polymarket.com/api/geoblock", timeout=SETTINGS.request_timeout_seconds)
    response.raise_for_status()
    return response.json()


def build_readiness_report() -> ReadinessReport:
    runtime = RuntimeStore()
    summary_path = SETTINGS.reports_dir / "evaluation_summary.json"
    summary = read_json(summary_path) if summary_path.exists() else {}
    geoblock = fetch_geoblock_status()
    resolved_rows = int(summary.get("resolved_rows", 0))
    brier_cal = float(summary.get("brier_calibrated", 1.0))
    brier_raw = float(summary.get("brier_uncalibrated", 1.0))
    pnl_base = float(summary.get("realized_pnl_base", summary.get("realized_pnl", 0.0)))
    pnl_stress = float(summary.get("realized_pnl_stress", pnl_base))
    max_drawdown = abs(float(summary.get("max_drawdown", 0.0)))
    max_drawdown_stress = abs(float(summary.get("max_drawdown_stress", max_drawdown)))

    checks = {
        "enough_resolved_event_days": resolved_rows >= SETTINGS.min_resolved_event_days,
        "calibration_improved": brier_cal <= brier_raw,
        "positive_post_cost_pnl_base": pnl_base > 0,
        "positive_post_cost_pnl_stress": pnl_stress > 0,
        "paper_run_streak": runtime.distinct_run_days_without_alerts(SETTINGS.paper_days_required)
        >= SETTINGS.paper_days_required,
        "drawdown_within_cap": max_drawdown <= SETTINGS.daily_loss_cap,
        "drawdown_within_cap_stress": max_drawdown_stress <= SETTINGS.daily_loss_cap,
        "geoblock_clear": not bool(geoblock.get("blocked", True)),
        "live_flags_present": SETTINGS.live_enabled and SETTINGS.allow_live,
    }

    details = {
        "resolved_rows": str(resolved_rows),
        "brier_raw": f"{brier_raw:.6f}",
        "brier_calibrated": f"{brier_cal:.6f}",
        "realized_pnl_base": f"{pnl_base:.2f}",
        "realized_pnl_stress": f"{pnl_stress:.2f}",
        "max_drawdown": f"{max_drawdown:.2f}",
        "max_drawdown_stress": f"{max_drawdown_stress:.2f}",
        "paper_days_ok": str(runtime.distinct_run_days_without_alerts(SETTINGS.paper_days_required)),
        "recent_alert_count": str(runtime.recent_alert_count(SETTINGS.paper_days_required)),
        "geoblock_country": str(geoblock.get("country", "")),
        "geoblock_blocked": str(geoblock.get("blocked", True)),
    }
    return ReadinessReport(
        generated_at=datetime.now(UTC),
        checks=checks,
        details=details,
        ready_for_live=all(checks.values()),
    )
