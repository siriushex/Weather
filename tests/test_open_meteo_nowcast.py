from __future__ import annotations

from datetime import datetime

from weather_poly_edge.weather.open_meteo import OpenMeteoClient


def test_remaining_hourly_max_uses_only_hours_left_in_day() -> None:
    hourly = {
        "time": [
            "2026-03-26T14:00",
            "2026-03-26T15:00",
            "2026-03-26T16:00",
            "2026-03-26T17:00",
        ],
        "temperature_2m": [12.0, 11.0, 9.0, 8.0],
    }

    remaining = OpenMeteoClient._remaining_hourly_max(
        hourly,
        datetime(2026, 3, 26).date(),
        datetime(2026, 3, 26, 16, 12),
    )

    assert remaining == 9.0


def test_remaining_hourly_member_maxes_collect_member_paths() -> None:
    hourly = {
        "time": ["2026-03-26T16:00", "2026-03-26T17:00"],
        "temperature_2m": [8.0, 7.0],
        "temperature_2m_member01": [9.0, 7.0],
        "temperature_2m_member02": [8.0, 6.0],
    }

    values = OpenMeteoClient._remaining_hourly_member_maxes(
        hourly,
        datetime(2026, 3, 26).date(),
        datetime(2026, 3, 26, 16, 1),
    )

    assert values == [8.0, 9.0, 8.0]
