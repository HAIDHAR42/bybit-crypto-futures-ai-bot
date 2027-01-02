"""Seven-agent research and paper-trading decision layer.

No exchange order endpoints are used here. OrdersAgent can only create
local simulated positions in paper_data.json.
"""
from dataclasses import dataclass
from typing import Any


def ema(values, period):
    if len(values) < period:
        return None
    alpha = 2.0 / (period + 1)
    value = sum(values[:period]) / period
    for item in values[period:]:
        value = item * alpha + value * (1.0 - alpha)
    return value


def atr(candles, period=14):
    if len(candles) < period + 1:
        return None
    ranges = []
    for i in range(1, len(candles)):
        cur, prev = candles[i], candles[i - 1]
        ranges.append(max(
            cur["high"] - cur["low"],
            abs(cur["high"] - prev["close"]),
            abs(cur["low"] - prev["close"])
        ))
    return sum(ranges[-period:]) / period


def rsi(values, period=14):
    if len(values) < period + 1:
        return None
    changes = [values[i] - values[i - 1] for i in range(1, len(values))]
    gains = [max(x, 0.0) for x in changes]
    losses = [max(-x, 0.0) for x in changes]
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - 100.0 / (1.0 + rs)


def macd(values):
    if len(values) < 60:
        return None
    series = []
    for i in range(34, len(values)):
        sample = values[:i + 1]
        series.append(ema(sample, 12) - ema(sample, 26))
    signal = ema(series, 9)
    if signal is None:
        return None
    return {"line": series[-1], "signal": signal, "histogram": series[-1] - signal}


def market_structure(candles, lookback=3):
    """Confirmed swing levels and simple BOS/CHOCH state."""
    if len(candles) < lookback * 2 + 10:
        return {"trend": "UNKNOWN", "bos": None, "choch": None,
                "swing_high": None, "swing_low": None}
    highs, lows = [], []
    for i in range(lookback, len(candles) - lookback):
        h, l = candles[i]["high"], candles[i]["low"]
        if all(h > candles[j]["high"] for j in range(i-lookback, i+lookback+1) if j != i):
            highs.append((i, h))
        if all(l < candles[j]["low"] for j in range(i-lookback, i+lookback+1) if j != i):
            lows.append((i, l))
    if len(highs) < 2 or len(lows) < 2:
        return {"trend": "UNKNOWN", "bos": None, "choch": None,
                "swing_high": highs[-1][1] if highs else None,
                "swing_low": lows[-1][1] if lows else None}
    last_close = candles[-1]["close"]
    prior_high = highs[-1][1]
    prior_low = lows[-1][1]
    high_progress = highs[-1][1] > highs[-2][1]
    low_progress = lows[-1][1] > lows[-2][1]
    lower_high = highs[-1][1] < highs[-2][1]
    lower_low = lows[-1][1] < lows[-2][1]
    trend = "BULLISH" if high_progress and low_progress else (
        "BEARISH" if lower_high and lower_low else "RANGE"
    )
    bos = "BULLISH" if last_close > prior_high else (
        "BEARISH" if last_close < prior_low else None
    )
    choch = None
    if trend == "BEARISH" and bos == "BULLISH":
        choch = "BULLISH"
    elif trend == "BULLISH" and bos == "BEARISH":
        choch = "BEARISH"
    return {"trend": trend, "bos": bos, "choch": choch,
            "swing_high": prior_high, "swing_low": prior_low}


def liquidity_sweep(candles, structure):
    if len(candles) < 2:
        return None
    last = candles[-1]
    high, low = structure.get("swing_high"), structure.get("swing_low")
    if high is not None and last["high"] > high and last["close"] < high:
        return "BEARISH"
    if low is not None and last["low"] < low and last["close"] > low:
        return "BULLISH"
    return None


def order_block(candles, direction, search=12):
    """Last opposite-colour candle before a directional displacement."""
    if len(candles) < 4:
        return None
    for i in range(len(candles) - 2, max(0, len(candles) - search - 1), -1):
        candle = candles[i]
        if direction == "BULLISH" and candle["close"] < candle["open"]:
            return {"low": candle["low"], "high": candle["high"], "index": i}
        if direction == "BEARISH" and candle["close"] > candle["open"]:
            return {"low": candle["low"], "high": candle["high"], "index": i}
    return None


def fair_value_gap(candles):
    if len(candles) < 3:
        return None
    a, c = candles[-3], candles[-1]
    if c["low"] > a["high"]:
        return {"direction": "BULLISH", "low": a["high"], "high": c["low"]}
    if c["high"] < a["low"]:
        return {"direction": "BEARISH", "low": c["high"], "high": a["low"]}
    return None


def engulfing(candles):
    if len(candles) < 2:
        return None
    prev, cur = candles[-2], candles[-1]
    if (cur["close"] > cur["open"] and prev["close"] < prev["open"]
            and cur["open"] <= prev["close"] and cur["close"] >= prev["open"]):
        return "BULLISH"
    if (cur["close"] < cur["open"] and prev["close"] > prev["open"]
            and cur["open"] >= prev["close"] and cur["close"] <= prev["open"]):
        return "BEARISH"
    return None


class PricesAgent:
    name = "Prices"
    @staticmethod
    def candles(fetcher, symbol, timeframe):
        return fetcher(symbol, timeframe)


class ResearchAgent:
    name = "Research"
    @staticmethod
    def analyze(h4, h1, m15, m5, config):
        h4_close = [x["close"] for x in h4]
        h1_close = [x["close"] for x in h1]
        m15_close = [x["close"] for x in m15]
        h4_fast = ema(h4_close, config["ema_fast"])
        h4_slow = ema(h4_close, config["ema_slow"])
        h1_fast = ema(h1_close, config["ema_fast"])
        h1_slow = ema(h1_close, config["ema_slow"])
        if any(x is None for x in (h4_fast, h4_slow, h1_fast, h1_slow)):
            return None
        h4_trend = "BULLISH" if h4_fast > h4_slow else "BEARISH"
        h1_trend = "BULLISH" if h1_fast > h1_slow else "BEARISH"
        h1_structure = market_structure(h1)
        m15_structure = market_structure(m15)
        sweep = liquidity_sweep(m15, m15_structure)
        ob = order_block(m15, h1_trend)
        fvg = fair_value_gap(m15)
        current_price = m5[-1]["close"]
        in_order_block = bool(ob and ob["low"] <= current_price <= ob["high"])
        in_fvg = bool(
            fvg and fvg["direction"] == h1_trend
            and fvg["low"] <= current_price <= fvg["high"]
        )
        return {
            "h4_trend": h4_trend, "h1_trend": h1_trend,
            "h1_structure": h1_structure, "m15_structure": m15_structure,
            "liquidity_sweep": sweep,
            "order_block": ob, "fvg": fvg,
            "in_order_block": in_order_block, "in_fvg": in_fvg,
            "rsi": rsi(m15_close, config["rsi_period"]),
            "macd": macd(m15_close), "atr": atr(m15),
            "m5_engulfing": engulfing(m5),
            "m15_price": m15[-1]["close"],
            "m5_price": m5[-1]["close"],
            "m15_volume": m15[-1]["volume"],
            "m15_average_volume": sum(x["volume"] for x in m15[-21:-1]) / 20
        }


class SignalsAgent:
    name = "Signals"
    @staticmethod
    def decide(research, config):
        if not research or not research["macd"] or not research["atr"]:
            return "HOLD", 0, ["insufficient indicators"]
        direction = research["h4_trend"]
        reasons = []
        if research["h1_trend"] != direction:
            return "HOLD", 0, ["H4/H1 trend disagreement"]
        if research["h1_structure"]["trend"] not in (direction, "RANGE"):
            return "HOLD", 0, ["H1 market structure disagrees with higher timeframe"]
        if direction == "BULLISH":
            rsi_ok = research["rsi"] >= config["minimum_rsi_buy"]
            macd_ok = research["macd"]["histogram"] > 0
            candle_ok = research["m5_engulfing"] == "BULLISH"
            volume_ok = research["m15_volume"] > research["m15_average_volume"]
            sweep_ok = research["liquidity_sweep"] == "BULLISH"
            bos_ok = (research["h1_structure"]["bos"] == "BULLISH"
                      or research["h1_structure"]["choch"] == "BULLISH"
                      or research["m15_structure"]["bos"] == "BULLISH"
                      or research["m15_structure"]["choch"] == "BULLISH")
            if rsi_ok: reasons.append("RSI bullish")
            if macd_ok: reasons.append("MACD momentum positive")
            if candle_ok: reasons.append("M5 bullish engulfing")
            if volume_ok: reasons.append("M15 volume expansion")
            if sweep_ok: reasons.append("sell-side liquidity swept")
            if bos_ok: reasons.append("bullish BOS/CHOCH")
            zone_ok = research["in_order_block"] or research["in_fvg"]
            if zone_ok: reasons.append("price inside bullish OB/FVG zone")
            context_ok = sweep_ok or bos_ok or zone_ok
            if rsi_ok and macd_ok and candle_ok and volume_ok and context_ok:
                return "BUY", min(100, 50 + 10 * sum([rsi_ok, macd_ok, candle_ok, volume_ok, context_ok])), reasons
        else:
            rsi_ok = research["rsi"] <= config["maximum_rsi_sell"]
            macd_ok = research["macd"]["histogram"] < 0
            candle_ok = research["m5_engulfing"] == "BEARISH"
            volume_ok = research["m15_volume"] > research["m15_average_volume"]
            sweep_ok = research["liquidity_sweep"] == "BEARISH"
            bos_ok = (research["h1_structure"]["bos"] == "BEARISH"
                      or research["h1_structure"]["choch"] == "BEARISH"
                      or research["m15_structure"]["bos"] == "BEARISH"
                      or research["m15_structure"]["choch"] == "BEARISH")
            if rsi_ok: reasons.append("RSI bearish")
            if macd_ok: reasons.append("MACD momentum negative")
            if candle_ok: reasons.append("M5 bearish engulfing")
            if volume_ok: reasons.append("M15 volume expansion")
            if sweep_ok: reasons.append("buy-side liquidity swept")
            if bos_ok: reasons.append("bearish BOS/CHOCH")
            zone_ok = research["in_order_block"] or research["in_fvg"]
            if zone_ok: reasons.append("price inside bearish OB/FVG zone")
            context_ok = sweep_ok or bos_ok or zone_ok
            if rsi_ok and macd_ok and candle_ok and volume_ok and context_ok:
                return "SELL", min(100, 50 + 10 * sum([rsi_ok, macd_ok, candle_ok, volume_ok, context_ok])), reasons
        return "HOLD", 0, reasons or ["entry confirmation incomplete"]


class SizingAgent:
    name = "Sizing"
    @staticmethod
    def plan(balance, research, signal, config):
        if signal not in ("BUY", "SELL") or balance <= 0:
            return None
        price = research["m5_price"]
        if price <= 0:
            return None

        # Position size is capped by account balance percentage.
        # TP/SL are percentage moves from each position's entry price.
        max_notional = balance * config.get("max_position_cash_pct", 2) / 100.0
        quantity = max_notional / price
        if quantity <= 0:
            return None

        stop_loss_pct = float(config.get("stop_loss_pct", 3.0))
        take_profit_pct = float(config.get("take_profit_pct", 10.0))
        if stop_loss_pct <= 0 or take_profit_pct <= 0:
            return None

        direction = 1 if signal == "BUY" else -1
        sl_distance = price * stop_loss_pct / 100.0
        tp_distance = price * take_profit_pct / 100.0
        sl = price - sl_distance if direction == 1 else price + sl_distance
        tp = price + tp_distance if direction == 1 else price - tp_distance
        rr = take_profit_pct / stop_loss_pct

        return {"entry_price": price, "quantity": quantity,
                "stop_loss": sl, "take_profit": tp,
                "risk_cash": max_notional * stop_loss_pct / 100.0,
                "notional": quantity * price,
                "risk_reward": rr, "direction": direction}


class OrdersAgent:
    name = "Orders"
    @staticmethod
    def paper_open(data, symbol, plan, config, provider):
        if config.get("paper_trading_only") is not True:
            raise RuntimeError("Safety lock: real trading is disabled")
        if not plan or len(data["positions"]) >= config["max_open_positions"]:
            return False
        if any(p["symbol"] == symbol for p in data["positions"]):
            return False
        fee = plan["entry_price"] * plan["quantity"] * config.get("fee_rate", 0.0006)
        if fee >= data["balance"]:
            return False
        position = {
            "symbol": symbol, "market_data_provider": provider,
            "direction": plan["direction"], "entry_price": plan["entry_price"],
            "quantity": plan["quantity"], "stop_loss": plan["stop_loss"],
            "take_profit": plan["take_profit"], "entry_fee": fee,
            "risk_cash": plan["risk_cash"], "risk_reward": plan["risk_reward"],
            "time": __import__("datetime").datetime.now(
                __import__("datetime").timezone.utc).isoformat()
        }
        data["balance"] -= fee
        data["positions"].append(position)
        data["trades"].append({
            "symbol": symbol, "market_data_provider": provider,
            "action": "BUY" if plan["direction"] == 1 else "SELL",
            "entry_price": plan["entry_price"], "quantity": plan["quantity"],
            "entry_fee": round(fee, 6), "risk_reward": plan["risk_reward"],
            "type": "PAPER", "time": position["time"]
        })
        return True


class TradeAgent:
    name = "Trade"
    @staticmethod
    def unrealized(position, price):
        return (price - position["entry_price"]) * position["quantity"] * position["direction"]


class ReportsAgent:
    name = "Reports"

    @staticmethod
    def daily_loss_guard(balance, positions, daily_starting_equity, limit_pct):
        unrealized = sum(
            (p.get("unrealized_pnl", 0) for p in positions)
        )
        equity = balance + unrealized
        starting = max(float(daily_starting_equity), 0.01)
        daily_pnl = equity - starting
        loss_pct = max(0.0, -daily_pnl / starting * 100.0)
        return {
            "equity": round(equity, 4),
            "daily_pnl": round(daily_pnl, 4),
            "daily_loss_pct": round(loss_pct, 4),
            "blocked": loss_pct >= float(limit_pct)
        }

    @staticmethod
    def snapshot(data, analyzed, signals, opened):
        return {
            "analyzed_markets": analyzed,
            "buy_sell_signals": signals,
            "new_positions": opened,
            "open_positions": len(data["positions"]),
            "closed_trades": sum(1 for x in data["trades"] if x.get("action") == "CLOSE"),
            "total_trades": len(data["trades"]),
            "balance": round(data["balance"], 4),
            "unrealized_pnl": round(sum(x.get("unrealized_pnl", 0) for x in data["positions"]), 4),
            "market_data_provider": data.get("market_data_provider")
        }
