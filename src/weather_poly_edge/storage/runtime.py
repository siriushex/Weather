from __future__ import annotations

from collections import defaultdict
from contextlib import contextmanager
from datetime import UTC, date, datetime
import sqlite3

from weather_poly_edge.config import SETTINGS
from weather_poly_edge.models.types import TradeSignal


SCHEMA = """
CREATE TABLE IF NOT EXISTS paper_runs (
    run_id TEXT PRIMARY KEY,
    run_started_at TEXT NOT NULL,
    run_finished_at TEXT,
    status TEXT NOT NULL,
    notes TEXT
);

CREATE TABLE IF NOT EXISTS paper_orders (
    order_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    market_id TEXT NOT NULL,
    token_id TEXT NOT NULL,
    side TEXT NOT NULL,
    station_code TEXT NOT NULL,
    executable_price REAL NOT NULL,
    fair_probability REAL NOT NULL,
    net_edge REAL NOT NULL,
    notional REAL NOT NULL,
    status TEXT NOT NULL,
    reason TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS paper_positions (
    position_id INTEGER PRIMARY KEY AUTOINCREMENT,
    market_id TEXT NOT NULL,
    token_id TEXT NOT NULL,
    station_code TEXT NOT NULL,
    side TEXT NOT NULL,
    qty REAL NOT NULL,
    avg_price REAL NOT NULL,
    notional REAL NOT NULL,
    opened_at TEXT NOT NULL,
    closed_at TEXT,
    realized_pnl REAL
);

CREATE TABLE IF NOT EXISTS integrity_alerts (
    alert_id INTEGER PRIMARY KEY AUTOINCREMENT,
    alert_type TEXT NOT NULL,
    detail TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS daily_location_forecasts (
    forecast_id INTEGER PRIMARY KEY AUTOINCREMENT,
    generated_at TEXT NOT NULL,
    contract_date TEXT NOT NULL,
    event_id TEXT NOT NULL,
    slug TEXT NOT NULL,
    city_name TEXT NOT NULL,
    station_code TEXT NOT NULL,
    source_family TEXT NOT NULL,
    local_timezone TEXT NOT NULL,
    unit TEXT NOT NULL,
    rounding_precision INTEGER NOT NULL,
    liquidity REAL NOT NULL,
    volume REAL NOT NULL,
    local_now TEXT NOT NULL,
    observed_high_so_far REAL,
    forecast_point_raw REAL NOT NULL,
    forecast_point_settlement REAL NOT NULL,
    top_temp_probability REAL NOT NULL,
    top_bucket_label TEXT NOT NULL,
    top_bucket_probability REAL NOT NULL,
    top_bucket_market_id TEXT NOT NULL,
    provider_count INTEGER NOT NULL,
    sample_count INTEGER NOT NULL,
    exact_temp_distribution_json TEXT NOT NULL,
    rationale TEXT NOT NULL
);
"""


class RuntimeStore:
    def __init__(self, db_path: str | None = None) -> None:
        self.db_path = db_path or str(SETTINGS.runtime_db)
        self._init_db()

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        try:
            yield connection
            connection.commit()
        finally:
            connection.close()

    def _init_db(self) -> None:
        with self.connect() as connection:
            connection.executescript(SCHEMA)

    def start_run(self, run_id: str) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                INSERT OR REPLACE INTO paper_runs (run_id, run_started_at, status)
                VALUES (?, ?, ?)
                """,
                (run_id, datetime.now(UTC).isoformat(), "running"),
            )

    def finish_run(self, run_id: str, status: str, notes: str = "") -> None:
        with self.connect() as connection:
            connection.execute(
                """
                UPDATE paper_runs
                SET run_finished_at = ?, status = ?, notes = ?
                WHERE run_id = ?
                """,
                (datetime.now(UTC).isoformat(), status, notes, run_id),
            )

    def record_order(
        self,
        run_id: str,
        signal: TradeSignal,
        notional: float,
        status: str,
        reason: str = "",
    ) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO paper_orders (
                    run_id, event_id, market_id, token_id, side, station_code,
                    executable_price, fair_probability, net_edge, notional, status,
                    reason, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    signal.event_id,
                    signal.market_id,
                    signal.token_id,
                    signal.side,
                    signal.station_code,
                    signal.executable_price,
                    signal.fair_probability,
                    signal.net_edge,
                    notional,
                    status,
                    reason,
                    datetime.now(UTC).isoformat(),
                ),
            )
            if status == "filled":
                qty = notional / signal.executable_price if signal.executable_price > 0 else 0.0
                connection.execute(
                    """
                    INSERT INTO paper_positions (
                        market_id, token_id, station_code, side, qty, avg_price, notional, opened_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        signal.market_id,
                        signal.token_id,
                        signal.station_code,
                        signal.side,
                        qty,
                        signal.executable_price,
                        notional,
                        datetime.now(UTC).isoformat(),
                    ),
                )

    def close_position(self, market_id: str, token_id: str, realized_price: float) -> None:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT position_id, qty, avg_price
                FROM paper_positions
                WHERE market_id = ? AND token_id = ? AND closed_at IS NULL
                """,
                (market_id, token_id),
            ).fetchall()
            for row in rows:
                realized_pnl = row["qty"] * (realized_price - row["avg_price"])
                connection.execute(
                    """
                    UPDATE paper_positions
                    SET closed_at = ?, realized_pnl = ?
                    WHERE position_id = ?
                    """,
                    (datetime.now(UTC).isoformat(), realized_pnl, row["position_id"]),
                )

    def record_alert(self, alert_type: str, detail: str) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO integrity_alerts (alert_type, detail, created_at)
                VALUES (?, ?, ?)
                """,
                (alert_type, detail, datetime.now(UTC).isoformat()),
            )

    def open_exposure(self) -> dict[str, float]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT station_code, SUM(notional) AS station_exposure
                FROM paper_positions
                WHERE closed_at IS NULL
                GROUP BY station_code
                """
            ).fetchall()
            exposure = defaultdict(float)
            for row in rows:
                exposure[row["station_code"]] = float(row["station_exposure"] or 0.0)
            return dict(exposure)

    def total_open_exposure(self) -> float:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT SUM(notional) AS total_exposure
                FROM paper_positions
                WHERE closed_at IS NULL
                """
            ).fetchone()
            return float(row["total_exposure"] or 0.0)

    def event_open_exposure(self, event_id: str) -> float:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT SUM(o.notional) AS event_exposure
                FROM paper_orders o
                LEFT JOIN paper_positions p
                  ON p.market_id = o.market_id AND p.token_id = o.token_id
                WHERE o.event_id = ?
                  AND o.status = 'filled'
                  AND (p.closed_at IS NULL OR p.closed_at = '')
                """,
                (event_id,),
            ).fetchone()
            return float(row["event_exposure"] or 0.0)

    def open_position_count(self) -> int:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT COUNT(*) AS position_count
                FROM paper_positions
                WHERE closed_at IS NULL
                """
            ).fetchone()
            return int(row["position_count"] or 0)

    def realized_pnl_by_day(self, target_day: date) -> float:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT SUM(realized_pnl) AS total_pnl
                FROM paper_positions
                WHERE closed_at IS NOT NULL AND substr(closed_at, 1, 10) = ?
                """,
                (target_day.isoformat(),),
            ).fetchone()
            return float(row["total_pnl"] or 0.0)

    def distinct_run_days_without_alerts(self, days: int) -> int:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT COUNT(DISTINCT substr(run_started_at, 1, 10)) AS day_count
                FROM paper_runs
                WHERE status = 'ok'
                  AND substr(run_started_at, 1, 10) >= date('now', ?)
                """,
                (f"-{days - 1} days",),
            ).fetchone()
            return int(row["day_count"] or 0)

    def recent_alert_count(self, days: int) -> int:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT COUNT(*) AS alert_count
                FROM integrity_alerts
                WHERE substr(created_at, 1, 10) >= date('now', ?)
                """,
                (f"-{days - 1} days",),
            ).fetchone()
            return int(row["alert_count"] or 0)

    def replace_daily_location_forecasts(
        self,
        contract_date: date,
        rows: list[dict[str, object]],
    ) -> None:
        with self.connect() as connection:
            connection.execute(
                "DELETE FROM daily_location_forecasts WHERE contract_date = ?",
                (contract_date.isoformat(),),
            )
            if not rows:
                return
            connection.executemany(
                """
                INSERT INTO daily_location_forecasts (
                    generated_at,
                    contract_date,
                    event_id,
                    slug,
                    city_name,
                    station_code,
                    source_family,
                    local_timezone,
                    unit,
                    rounding_precision,
                    liquidity,
                    volume,
                    local_now,
                    observed_high_so_far,
                    forecast_point_raw,
                    forecast_point_settlement,
                    top_temp_probability,
                    top_bucket_label,
                    top_bucket_probability,
                    top_bucket_market_id,
                    provider_count,
                    sample_count,
                    exact_temp_distribution_json,
                    rationale
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        str(row["generated_at"]),
                        str(row["contract_date"]),
                        str(row["event_id"]),
                        str(row["slug"]),
                        str(row["city_name"]),
                        str(row["station_code"]),
                        str(row["source_family"]),
                        str(row["local_timezone"]),
                        str(row["unit"]),
                        int(row["rounding_precision"]),
                        float(row["liquidity"]),
                        float(row["volume"]),
                        str(row["local_now"]),
                        None if row["observed_high_so_far"] is None else float(row["observed_high_so_far"]),
                        float(row["forecast_point_raw"]),
                        float(row["forecast_point_settlement"]),
                        float(row["top_temp_probability"]),
                        str(row["top_bucket_label"]),
                        float(row["top_bucket_probability"]),
                        str(row["top_bucket_market_id"]),
                        int(row["provider_count"]),
                        int(row["sample_count"]),
                        str(row["exact_temp_distribution_json"]),
                        str(row["rationale"]),
                    )
                    for row in rows
                ],
            )
