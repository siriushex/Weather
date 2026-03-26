from __future__ import annotations

from weather_poly_edge.weather.hko_daily_extract import HkoDailyExtractClient


def test_extract_daily_max_from_monthly_payload() -> None:
    payload = {
        "stn": {
            "data": [
                {
                    "month": "3",
                    "dayData": [
                        ["28", "1010.4", "20.8", "19.8", "18.7", "18.6", "92", "91", "0.1"],
                        ["29", "1011.0", "21.1", "20.0", "18.9", "18.5", "90", "87", "0.0"],
                    ],
                }
            ]
        }
    }
    assert HkoDailyExtractClient.extract_daily_max(payload, 3, 29) == 21.1
