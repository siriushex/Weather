from __future__ import annotations

from datetime import UTC, datetime

from weather_poly_edge.models.types import ReadinessReport, TradeSignal
from weather_poly_edge.storage.runtime import RuntimeStore


def test_runtime_store_records_and_settles_yes_no_positions(tmp_path) -> None:
    store = RuntimeStore(str(tmp_path / "runtime.db"))
    store.start_run("run-1")
    yes_signal = TradeSignal(
        event_id="event-1",
        market_id="market-1",
        token_id="yes-token",
        side="YES",
        fair_probability=0.6,
        market_probability=0.5,
        executable_price=0.4,
        raw_edge=0.1,
        net_edge=0.1,
        confidence=0.8,
        horizon_hours=12.0,
        station_code="KAUS",
        forecast_timestamp=datetime.now(UTC),
        rationale_summary="test",
    )
    no_signal = yes_signal.model_copy(update={"token_id": "no-token", "side": "NO"})
    store.record_order("run-1", yes_signal, notional=40.0, status="filled")
    store.record_order("run-1", no_signal, notional=30.0, status="filled")
    assert store.open_position_count() == 2
    store.close_position("market-1", "yes-token", realized_price=1.0)
    store.close_position("market-1", "no-token", realized_price=0.0)
    assert store.open_position_count() == 0

