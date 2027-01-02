import unittest

from agents import (
    ema, rsi, atr, fair_value_gap, engulfing, market_structure,
    liquidity_sweep, SizingAgent, OrdersAgent, ReportsAgent
)


def candle(o, h, l, c, volume=100):
    return {"open": o, "high": h, "low": l, "close": c, "volume": volume}


class AgentMathTests(unittest.TestCase):
    def test_ema_and_rsi_return_values(self):
        values = [float(x) for x in range(1, 221)]
        self.assertGreater(ema(values, 50), 0)
        self.assertGreater(rsi(values, 14), 50)

    def test_atr_is_positive(self):
        candles = [candle(10+i, 12+i, 9+i, 11+i) for i in range(30)]
        self.assertGreater(atr(candles), 0)

    def test_bullish_fvg(self):
        candles = [
            candle(10, 11, 9, 10.5),
            candle(10.5, 12, 10, 11.8),
            candle(12, 14, 12, 13.5)
        ]
        gap = fair_value_gap(candles)
        self.assertEqual(gap["direction"], "BULLISH")

    def test_bullish_engulfing(self):
        candles = [candle(11, 11.2, 9.5, 10), candle(9.8, 12, 9.7, 11.5)]
        self.assertEqual(engulfing(candles), "BULLISH")

    def test_sizing_uses_percentage_targets_and_notional_cap(self):
        config = {
            "max_position_cash_pct": 2,
            "stop_loss_pct": 3,
            "take_profit_pct": 10
        }
        plan = SizingAgent.plan(1000, {"m5_price": 100, "atr": 2}, "BUY", config)
        self.assertIsNotNone(plan)
        self.assertAlmostEqual(plan["notional"], 20.0)
        self.assertAlmostEqual(
            (plan["entry_price"] - plan["stop_loss"]) / plan["entry_price"] * 100, 3.0
        )
        self.assertAlmostEqual(
            (plan["take_profit"] - plan["entry_price"]) / plan["entry_price"] * 100, 10.0
        )
        self.assertAlmostEqual(plan["risk_reward"], 10 / 3)

    def test_market_structure_returns_required_fields(self):
        candles = []
        for i in range(80):
            base = 100 + i * 0.4
            candles.append(candle(base, base + 2, base - 1, base + 1))
        structure = market_structure(candles)
        self.assertIn("trend", structure)
        self.assertIn("bos", structure)
        self.assertIn("swing_high", structure)

    def test_daily_loss_guard_blocks_at_three_percent(self):
        positions = [{"unrealized_pnl": -25.0}]
        guard = ReportsAgent.daily_loss_guard(
            balance=970.0,
            positions=positions,
            daily_starting_equity=1000.0,
            limit_pct=3.0
        )
        self.assertTrue(guard["blocked"])
        self.assertAlmostEqual(guard["daily_loss_pct"], 5.5)

    def test_daily_loss_guard_allows_below_limit(self):
        guard = ReportsAgent.daily_loss_guard(
            balance=990.0,
            positions=[],
            daily_starting_equity=1000.0,
            limit_pct=3.0
        )
        self.assertFalse(guard["blocked"])

    def test_orders_agent_refuses_non_paper_mode(self):
        with self.assertRaises(RuntimeError):
            OrdersAgent.paper_open(
                {"balance": 1000, "positions": [], "trades": []},
                "BTCUSDT",
                {"entry_price": 100, "quantity": 1, "direction": 1,
                 "stop_loss": 98, "take_profit": 104, "risk_cash": 10,
                 "risk_reward": 2},
                {"paper_trading_only": False, "max_open_positions": 5},
                "OKX"
            )


if __name__ == "__main__":
    unittest.main()
