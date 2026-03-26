from __future__ import annotations

from collections.abc import Iterable
from typing import Any

import httpx

from weather_poly_edge.config import SETTINGS
from weather_poly_edge.models.types import ExecutionEstimate


class ClobReadClient:
    def __init__(self, base_url: str | None = None, timeout: float | None = None) -> None:
        self.base_url = base_url or SETTINGS.clob_url
        self.timeout = timeout or SETTINGS.request_timeout_seconds

    def _client(self) -> httpx.Client:
        return httpx.Client(base_url=self.base_url, timeout=self.timeout)

    @staticmethod
    def _empty_book(token_id: str) -> dict[str, Any]:
        return {"token_id": token_id, "bids": [], "asks": [], "not_found": True}

    @staticmethod
    def _empty_history(token_id: str) -> dict[str, Any]:
        return {"token_id": token_id, "history": [], "not_found": True}

    def get_order_book(self, token_id: str) -> dict[str, Any]:
        with self._client() as client:
            response = client.get("/book", params={"token_id": token_id})
            if response.status_code == 404:
                return self._empty_book(token_id)
            response.raise_for_status()
            return response.json()

    def get_price_history(self, token_id: str, interval: str = "max") -> dict[str, Any]:
        with self._client() as client:
            response = client.get(
                "/prices-history",
                params={"market": token_id, "interval": interval},
            )
            if response.status_code == 404:
                return self._empty_history(token_id)
            response.raise_for_status()
            return response.json()

    @staticmethod
    def _sorted_levels(book: dict[str, Any], side: str) -> list[dict[str, Any]]:
        if side == "BUY":
            levels = book.get("asks") or []
        else:
            levels = book.get("bids") or []
        return sorted(
            levels,
            key=lambda level: float(level["price"]),
            reverse=side != "BUY",
        )

    @staticmethod
    def best_bid(book: dict[str, Any]) -> float | None:
        bids = book.get("bids") or []
        if not bids:
            return None
        return max(float(level["price"]) for level in bids)

    @staticmethod
    def best_ask(book: dict[str, Any]) -> float | None:
        asks = book.get("asks") or []
        if not asks:
            return None
        return min(float(level["price"]) for level in asks)

    @staticmethod
    def midpoint(book: dict[str, Any]) -> float | None:
        bid = ClobReadClient.best_bid(book)
        ask = ClobReadClient.best_ask(book)
        if bid is None and ask is None:
            return None
        if bid is None:
            return ask
        if ask is None:
            return bid
        return (bid + ask) / 2

    @staticmethod
    def estimate_buy_execution(book: dict[str, Any], notional: float) -> ExecutionEstimate:
        if notional <= 0:
            return ExecutionEstimate(
                requested_notional=notional,
                filled_notional=0.0,
                filled_shares=0.0,
                fill_ratio=0.0,
            )

        asks = ClobReadClient._sorted_levels(book, "BUY")
        if not asks:
            return ExecutionEstimate(
                requested_notional=notional,
                filled_notional=0.0,
                filled_shares=0.0,
                fill_ratio=0.0,
            )

        remaining = notional
        spent = 0.0
        shares = 0.0
        best_price: float | None = None
        worst_price: float | None = None
        levels_used = 0

        for level in asks:
            price = float(level["price"])
            size = float(level["size"])
            if price <= 0 or size <= 0:
                continue
            if best_price is None:
                best_price = price
            level_notional = price * size
            levels_used += 1
            if remaining <= level_notional:
                shares += remaining / price
                spent += remaining
                worst_price = price
                remaining = 0.0
                break
            shares += size
            spent += level_notional
            remaining -= level_notional
            worst_price = price

        average_price = spent / shares if shares > 0 else None
        fill_ratio = min(spent / notional, 1.0) if notional > 0 else 0.0
        price_impact_bps = 0.0
        if average_price is not None and best_price and best_price > 0:
            price_impact_bps = max(0.0, (average_price - best_price) / best_price * 10_000.0)

        return ExecutionEstimate(
            requested_notional=notional,
            filled_notional=spent,
            filled_shares=shares,
            average_price=average_price,
            best_price=best_price,
            worst_price=worst_price,
            fill_ratio=fill_ratio,
            levels_used=levels_used,
            price_impact_bps=price_impact_bps,
        )

    @staticmethod
    def liquidity_at_or_better(book: dict[str, Any], limit_price: float, side: str) -> float:
        levels: Iterable[dict[str, Any]]
        if side == "BUY":
            levels = book.get("asks") or []
            comparator = lambda price: price <= limit_price
        else:
            levels = book.get("bids") or []
            comparator = lambda price: price >= limit_price
        total = 0.0
        for level in levels:
            price = float(level["price"])
            if comparator(price):
                total += float(level["size"])
        return total
