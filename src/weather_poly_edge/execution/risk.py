from __future__ import annotations

from datetime import UTC, datetime

from weather_poly_edge.config import SETTINGS
from weather_poly_edge.models.types import TradeSignal
from weather_poly_edge.storage.runtime import RuntimeStore


def kelly_fraction(probability: float, price: float) -> float:
    if price <= 0 or price >= 1:
        return 0.0
    edge = probability - price
    if edge <= 0:
        return 0.0
    return max(0.0, edge / (1.0 - price))


def size_signal(signal: TradeSignal, runtime_store: RuntimeStore) -> tuple[float, list[str]]:
    flags: list[str] = []
    if signal.net_edge <= 0:
        flags.append("non_positive_net_edge")
        return 0.0, flags

    today_pnl = runtime_store.realized_pnl_by_day(datetime.now(UTC).date())
    if today_pnl <= -SETTINGS.daily_loss_cap:
        flags.append("daily_loss_cap_reached")
        return 0.0, flags

    station_exposure = runtime_store.open_exposure().get(signal.station_code, 0.0)
    total_exposure = runtime_store.total_open_exposure()
    event_exposure = runtime_store.event_open_exposure(signal.event_id)
    if station_exposure >= SETTINGS.max_station_exposure:
        flags.append("station_exposure_limit")
        return 0.0, flags
    if total_exposure >= SETTINGS.max_total_exposure:
        flags.append("total_exposure_limit")
        return 0.0, flags
    if event_exposure >= SETTINGS.max_event_exposure:
        flags.append("event_exposure_limit")
        return 0.0, flags
    if runtime_store.open_position_count() >= SETTINGS.max_open_orders:
        flags.append("max_open_orders_limit")
        return 0.0, flags

    base_fraction = kelly_fraction(signal.fair_probability, signal.executable_price)
    capped_fraction = min(base_fraction * SETTINGS.kelly_fraction, 0.02)
    notional = SETTINGS.paper_bankroll * capped_fraction
    notional = min(notional, SETTINGS.max_event_exposure - event_exposure)
    notional = min(notional, SETTINGS.max_station_exposure - station_exposure)
    notional = min(notional, SETTINGS.max_total_exposure - total_exposure)
    if notional <= 0:
        flags.append("notional_clipped_to_zero")
        return 0.0, flags
    return round(notional, 2), flags
