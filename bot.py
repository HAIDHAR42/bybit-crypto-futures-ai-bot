
import json
import os
import time
import requests
from datetime import datetime, timezone

# BYBIT CRYPTO FUTURES AI BOT V1.0
# PAPER TRADING ONLY - NO REAL ORDERS

CONFIG_FILE = "config.json"
DATA_FILE = "paper_data.json"

BASE_URL = "https://api.bybit.com"
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "Bybit-Paper-AI-Bot/1.0"})


def load_config():
    with open(CONFIG_FILE, "r") as f:
        return json.load(f)


def load_data(config):
    if os.path.exists(DATA_FILE):
        with open(DATA_FILE, "r") as f:
            data = json.load(f)
    else:
        data = {
            "balance": config["starting_balance_usd"],
            "positions": [],
            "trades": [],
            "last_update": None
        }

    data.setdefault("positions", [])
    data.setdefault("trades", [])
    return data


def save_data(data):
    data["last_update"] = datetime.now(
        timezone.utc
    ).isoformat()

    with open(DATA_FILE, "w") as f:
        json.dump(data, f, indent=4)


def api_get(endpoint, params):
    response = SESSION.get(
        BASE_URL + endpoint,
        params=params,
        timeout=20
    )
    response.raise_for_status()

    result = response.json()

    if result.get("retCode") != 0:
        raise ValueError(result.get("retMsg", "Bybit API error"))

    return result.get("result", {})


def get_all_symbols():
    symbols = []
    cursor = None

    while True:
        params = {
            "category": "linear",
            "status": "Trading",
            "limit": 1000
        }

        if cursor:
            params["cursor"] = cursor

        result = api_get(
            "/v5/market/instruments-info",
            params
        )

        for item in result.get("list", []):
            if (
                item.get("quoteCoin") == "USDT"
                and item.get("settleCoin") == "USDT"
                and item.get("contractType") == "LinearPerpetual"
            ):
                symbols.append(item["symbol"])

        cursor = result.get("nextPageCursor")

        if not cursor:
            break

    return symbols


def get_tickers():
    result = api_get(
        "/v5/market/tickers",
        {"category": "linear"}
    )

    return {
        item["symbol"]: item
        for item in result.get("list", [])
    }


def fetch_candles(symbol, interval):
    result = api_get(
        "/v5/market/kline",
        {
            "category": "linear",
            "symbol": symbol,
            "interval": interval,
            "limit": 250
        }
    )

    candles = []

    for item in reversed(result.get("list", [])):
        candles.append({
            "time": int(item[0]),
            "open": float(item[1]),
            "high": float(item[2]),
            "low": float(item[3]),
            "close": float(item[4]),
            "volume": float(item[5])
        })

    # Ignore the latest potentially unfinished candle
    return candles[:-1]


def calculate_ema(values, period):
    if len(values) < period:
        return None

    multiplier = 2 / (period + 1)
    ema = sum(values[:period]) / period

    for value in values[period:]:
        ema = (
            value * multiplier
            + ema * (1 - multiplier)
        )

    return ema


def calculate_rsi(values, period=14):
    if len(values) < period + 1:
        return None

    changes = [
        values[i] - values[i - 1]
        for i in range(1, len(values))
    ]

    gains = [max(x, 0) for x in changes]
    losses = [max(-x, 0) for x in changes]

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    for i in range(period, len(gains)):
        avg_gain = (
            avg_gain * (period - 1) + gains[i]
        ) / period

        avg_loss = (
            avg_loss * (period - 1) + losses[i]
        ) / period

    if avg_loss == 0:
        return 100.0

    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))


def calculate_macd(values):
    if len(values) < 35:
        return None

    fast = calculate_ema(values, 12)
    slow = calculate_ema(values, 26)

    if fast is None or slow is None:
        return None

    return fast - slow


def calculate_atr(candles, period=14):
    if len(candles) < period + 1:
        return None

    ranges = []

    for i in range(1, len(candles)):
        current = candles[i]
        previous = candles[i - 1]

        ranges.append(max(
            current["high"] - current["low"],
            abs(current["high"] - previous["close"]),
            abs(current["low"] - previous["close"])
        ))

    return sum(ranges[-period:]) / period


def analyze_market(symbol, config):
    h1 = fetch_candles(symbol, "60")
    m15 = fetch_candles(symbol, "15")

    h1_closes = [x["close"] for x in h1]
    m15_closes = [x["close"] for x in m15]

    fast_h1 = calculate_ema(h1_closes, config["ema_fast"])
    slow_h1 = calculate_ema(h1_closes, config["ema_slow"])

    fast_m15 = calculate_ema(m15_closes, config["ema_fast"])
    slow_m15 = calculate_ema(m15_closes, config["ema_slow"])

    rsi = calculate_rsi(
        m15_closes, config["rsi_period"]
    )

    macd = calculate_macd(m15_closes)
    atr = calculate_atr(m15)

    if None in (
        fast_h1, slow_h1, fast_m15,
        slow_m15, rsi, macd, atr
    ):
        return None

    volume_values = [x["volume"] for x in m15[-21:-1]]

    if not volume_values:
        return None

    average_volume = sum(volume_values) / len(volume_values)
    current_volume = m15[-1]["volume"]

    volume_confirmed = current_volume > average_volume

    bullish = (
        fast_h1 > slow_h1
        and fast_m15 > slow_m15
        and rsi >= config["minimum_rsi_buy"]
        and macd > 0
        and volume_confirmed
    )

    bearish = (
        fast_h1 < slow_h1
        and fast_m15 < slow_m15
        and rsi <= config["maximum_rsi_sell"]
        and macd < 0
        and volume_confirmed
    )

    signal = "HOLD"

    if bullish:
        signal = "BUY"
    elif bearish:
        signal = "SELL"

    return {
        "symbol": symbol,
        "price": m15[-1]["close"],
        "rsi": rsi,
        "macd": macd,
        "atr": atr,
        "h1_trend": "BULLISH" if fast_h1 > slow_h1 else "BEARISH",
        "m15_trend": "BULLISH" if fast_m15 > slow_m15 else "BEARISH",
        "volume_confirmed": volume_confirmed,
        "signal": signal
    }


def close_position(data, position, price, reason):
    direction = position["direction"]

    pnl = (
        (price - position["entry_price"])
        * position["quantity"]
        * direction
    )

    data["balance"] += pnl

    data["trades"].append({
        "symbol": position["symbol"],
        "action": "CLOSE",
        "entry_price": position["entry_price"],
        "exit_price": price,
        "profit": round(pnl, 4),
        "reason": reason,
        "time": datetime.now(timezone.utc).isoformat()
    })

    data["positions"].remove(position)

    print(
        "POSITION CLOSED:",
        position["symbol"],
        reason,
        "P/L:",
        round(pnl, 2)
    )


def manage_positions(data, results):
    prices = {
        item["symbol"]: item["price"]
        for item in results
    }

    for position in data["positions"][:]:
        symbol = position["symbol"]

        if symbol not in prices:
            continue

        price = prices[symbol]
        direction = position["direction"]

        if direction == 1:
            if price <= position["stop_loss"]:
                close_position(
                    data, position,
                    position["stop_loss"], "STOP LOSS"
                )
            elif price >= position["take_profit"]:
                close_position(
                    data, position,
                    position["take_profit"], "TAKE PROFIT"
                )

        else:
            if price >= position["stop_loss"]:
                close_position(
                    data, position,
                    position["stop_loss"], "STOP LOSS"
                )
            elif price <= position["take_profit"]:
                close_position(
                    data, position,
                    position["take_profit"], "TAKE PROFIT"
                )


def open_position(data, result, config):
    if config.get("paper_trading_only") is not True:
        raise RuntimeError("REAL TRADING IS DISABLED")

    symbol = result["symbol"]

    if any(p["symbol"] == symbol for p in data["positions"]):
        return

    if len(data["positions"]) >= config["max_open_positions"]:
        return

    signal = result["signal"]

    if signal not in ("BUY", "SELL"):
        return

    price = result["price"]
    atr = result["atr"]

    if price <= 0 or atr <= 0:
        return

    direction = 1 if signal == "BUY" else -1

    sl_distance = atr * config["stop_loss_atr_multiplier"]
    tp_distance = atr * config["take_profit_atr_multiplier"]

    risk_amount = (
        data["balance"]
        * config["risk_per_trade_pct"] / 100
    )

    quantity = risk_amount / sl_distance

    # Limit position notional to 20% of balance
    max_notional = data["balance"] * 0.20
    quantity = min(quantity, max_notional / price)

    if direction == 1:
        stop_loss = price - sl_distance
        take_profit = price + tp_distance
    else:
        stop_loss = price + sl_distance
        take_profit = price - tp_distance

    position = {
        "symbol": symbol,
        "direction": direction,
        "entry_price": price,
        "quantity": quantity,
        "stop_loss": stop_loss,
        "take_profit": take_profit,
        "time": datetime.now(timezone.utc).isoformat()
    }

    data["positions"].append(position)

    data["trades"].append({
        "symbol": symbol,
        "action": signal,
        "entry_price": price,
        "quantity": quantity,
        "time": datetime.now(timezone.utc).isoformat(),
        "type": "PAPER"
    })

    print("PAPER TRADE OPENED:", symbol, signal)


def run_cycle():
    config = load_config()
    data = load_data(config)

    if config.get("paper_trading_only") is not True:
        raise RuntimeError("PAPER TRADING ONLY MODE REQUIRED")

    print("=" * 45)
    print("BYBIT CRYPTO FUTURES AI BOT V1.0")
    print("MODE: PAPER TRADING ONLY")
    print("BALANCE:", round(data["balance"], 2))
    print("=" * 45)

    symbols = get_all_symbols()
    tickers = get_tickers()

    minimum_turnover = config["minimum_24h_turnover_usd"]

    candidates = []

    for symbol in symbols:
        ticker = tickers.get(symbol)

        if not ticker:
            continue

        turnover = float(ticker.get("turnover24h", 0))

        if turnover >= minimum_turnover:
            candidates.append(symbol)

    print("ALL USDT PERPETUAL SYMBOLS:", len(symbols))
    print("SYMBOLS PASSING TURNOVER FILTER:", len(candidates))

    results = []

    for index, symbol in enumerate(candidates, 1):
        try:
            result = analyze_market(symbol, config)

            if result:
                results.append(result)

                print(
                    f"[{index}/{len(candidates)}]",
                    symbol,
                    "| RSI:", round(result["rsi"], 2),
                    "| H1:", result["h1_trend"],
                    "| M15:", result["m15_trend"],
                    "| SIGNAL:", result["signal"]
                )

        except (
            requests.RequestException,
            ValueError,
            KeyError,
            TypeError
        ) as error:
            print("DATA ERROR:", symbol, str(error))

        time.sleep(0.12)

    manage_positions(data, results)

    for result in results:
        open_position(data, result, config)

    save_data(data)

    print("=" * 45)
    print("ANALYZED MARKETS:", len(results))
    print("OPEN POSITIONS:", len(data["positions"]))
    print("TOTAL TRADES:", len(data["trades"]))
    print("FINAL BALANCE:", round(data["balance"], 2))
    print("CYCLE COMPLETED")
    print("=" * 45)


if __name__ == "__main__":
    run_cycle()
    
