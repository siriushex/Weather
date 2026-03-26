from __future__ import annotations

from weather_poly_edge.markets.clob import ClobReadClient


def test_estimate_buy_execution_sweeps_multiple_levels() -> None:
    book = {
        "asks": [
            {"price": "0.40", "size": "100"},
            {"price": "0.45", "size": "200"},
        ]
    }

    estimate = ClobReadClient.estimate_buy_execution(book, 50.0)

    assert round(estimate.average_price or 0.0, 6) == round(50.0 / (100 + (10.0 / 0.45)), 6)
    assert estimate.fill_ratio == 1.0
    assert estimate.levels_used == 2
    assert estimate.price_impact_bps > 0.0


def test_estimate_buy_execution_reports_partial_fill() -> None:
    book = {
        "asks": [
            {"price": "0.40", "size": "100"},
            {"price": "0.50", "size": "100"},
        ]
    }

    estimate = ClobReadClient.estimate_buy_execution(book, 120.0)

    assert estimate.filled_notional == 90.0
    assert round(estimate.fill_ratio, 4) == 0.75
    assert estimate.average_price == 0.45
