from __future__ import annotations

import json
from pathlib import Path


FIXTURES = Path(__file__).parent / "fixtures" / "polymarket"


def test_polymarket_fixtures_have_required_contract_fields() -> None:
    for fixture_name in ("austin_event.json", "warsaw_event.json"):
        payload = json.loads((FIXTURES / fixture_name).read_text(encoding="utf-8"))
        assert payload["resolutionSource"]
        assert payload["markets"]
        for market in payload["markets"]:
            assert "clobTokenIds" in market
            assert "orderPriceMinTickSize" in market
            assert "orderMinSize" in market
            assert market["groupItemTitle"]

