from __future__ import annotations

import os

from weather_poly_edge.config import SETTINGS
from weather_poly_edge.execution.paper import PaperTrader
from weather_poly_edge.reporting.eval import build_readiness_report


class LiveTrader:
    def __init__(self) -> None:
        self.paper = PaperTrader()

    def ensure_ready(self) -> None:
        report = build_readiness_report()
        if not SETTINGS.live_enabled or not SETTINGS.allow_live:
            raise RuntimeError("live mode is disabled by configuration")
        if not report.ready_for_live:
            raise RuntimeError("live readiness checks failed")
        if not os.getenv("POLYMARKET_PRIVATE_KEY"):
            raise RuntimeError("POLYMARKET_PRIVATE_KEY is required for live mode")

    def run_once(self) -> dict[str, int]:
        self.ensure_ready()
        try:
            from py_clob_client.client import ClobClient
            from py_clob_client.clob_types import OrderArgs, OrderType
            from py_clob_client.order_builder.constants import BUY
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError("py-clob-client is not available") from exc

        stats = self.paper.run_once()
        if stats["filled"] == 0:
            return stats

        client = ClobClient(
            SETTINGS.clob_url,
            key=os.environ["POLYMARKET_PRIVATE_KEY"],
            chain_id=137,
            signature_type=int(os.getenv("POLYMARKET_SIGNATURE_TYPE", "0")),
            funder=os.getenv("POLYMARKET_FUNDER"),
        )
        client.set_api_creds(client.create_or_derive_api_creds())

        runtime = self.paper.runtime
        with runtime.connect() as connection:
            rows = connection.execute(
                """
                SELECT market_id, token_id, executable_price, notional
                FROM paper_orders
                WHERE status = 'filled'
                ORDER BY order_id DESC
                LIMIT ?
                """,
                (stats["filled"],),
            ).fetchall()
        for row in rows:
            size = float(row["notional"]) / float(row["executable_price"])
            order = OrderArgs(
                token_id=row["token_id"],
                price=float(row["executable_price"]),
                size=size,
                side=BUY,
            )
            signed = client.create_order(order)
            client.post_order(signed, OrderType.GTC)
        return stats

