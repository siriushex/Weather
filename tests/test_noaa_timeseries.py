from __future__ import annotations

from weather_poly_edge.weather.noaa_timeseries import NoaaTimeseriesClient


def test_extract_public_token_from_weather_gov_js() -> None:
    body = "// This Synoptic API key is for weather.gov websites/queries\nvar mesoToken='abcdef1234567890';"
    assert NoaaTimeseriesClient.extract_public_token(body) == "abcdef1234567890"
