
import json
import os
import time
import requests
from datetime import datetime, timezone

# BYBIT CRYPTO FUTURES AI BOT V2.0
# PAPER TRADING ONLY - NO REAL ORDERS

CONFIG_FILE = "config.json"
DATA_FILE = "paper_data.json"

BASE_URLS = ("https://api.bybit.com", "https://api.bytick.com")
FEE_RATE = 0.0006
MAX_RETRIES = 3
REQUEST_DELAY = 0.15

SESSION = requests.Session()
SESSION.headers.update({
    "User-Agent": "Bybit-Crypto-AI-Paper-Bot/2.0"
})


def config_provider():
    provider = str(_ACTIVE_CONFIG.get("market_data_provider", "bybit")).lower()
    if provider not in ("bybit", "okx"):
        raise RuntimeError(f"Unsupported market_data_provider: {provider}")
    return provider


_ACTIVE_CONFIG = {}


def now():
    return datetime.now(timezone.utc).isoformat()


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
    data.setdefault("last_update", None)

    return data


def save_data(data):
    data["last_update"] = now()

    temp_file = DATA_FILE + ".tmp"

    with open(temp_file, "w") as f:
        json.dump(data, f, indent=4)

    os.replace(temp_file, DATA_FILE)


def api_get(endpoint, params):
    last_error = None

    for base_url in BASE_URLS:
        for attempt in range(MAX_RETRIES):
            try:
                response = SESSION.get(
                    base_url + endpoint,
                    params=params,
                    timeout=25
                )

                # Try the documented alternate Bybit hostname if this one
                # is unavailable from the current runner network.
                if response.status_code == 403:
                    last_error = RuntimeError(
                        f"Bybit access blocked by upstream network policy (HTTP 403) at {base_url}"
                    )
                    break

                response.raise_for_status()
                result = response.json()

                if result.get("retCode") == 0:
                    return result.get("result", {})

                if result.get("retCode") in (10006, 10018):
                    time.sleep(2 + attempt * 2)
                    continue

                raise ValueError(result.get("retMsg", "Bybit API error"))

            except requests.RequestException as error:
                last_error = error
                if attempt == MAX_RETRIES - 1:
                    break
                time.sleep(2 + attempt)

    raise RuntimeError(
        f"All official Bybit API hosts failed. Last error: {last_error}"
    )


def okx_get(endpoint, params):
    response = SESSION.get(
        "https://www.okx.com" + endpoint,
        params=params,
        timeout=25
    )
    response.raise_for_status()
    payload = response.json()
    if payload.get("code") != "0":
        raise RuntimeError(
            f"OKX public market-data error: {payload.get('code')} {payload.get('msg')}"
        )
    return payload.get("data", [])


def to_okx_swap_id(symbol):
    if not symbol.endswith("USDT"):
        raise ValueError(f"Unsupported USDT perpetual symbol: {symbol}")
    base = symbol[:-4]
    return f"{base}-USDT-SWAP"


def get_all_symbols():
    if config_provider() == "okx":
        instruments = okx_get(
            "/api/v5/public/instruments",
            {"instType": "SWAP"}
        )
        return sorted({
            item["instId"].replace("-", "").replace("SWAP", "")
            for item in instruments
            if item.get("state") == "live"
            and item.get("settleCcy") == "USDT"
            and item.get("instId", "").endswith("-USDT-SWAP")
        })

    symbols = []
    cursor = None
    seen_cursors = set()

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

        if not cursor or cursor in seen_cursors:
            break

        seen_cursors.add(cursor)
        time.sleep(REQUEST_DELAY)

    return sorted(set(symbols))


def get_tickers():
    if config_provider() == "okx":
        rows = okx_get(
            "/api/v5/market/tickers",
            {"instType": "SWAP"}
        )
        tickers = {}
        for item in rows:
            inst_id = item.get("instId", "")
            if not inst_id.endswith("-USDT-SWAP"):
                continue
            symbol = inst_id.replace("-", "").replace("SWAP", "")
            last = float(item.get("last") or 0)
            base_volume = float(item.get("volCcy24h") or 0)
            tickers[symbol] = {
                "lastPrice": str(last),
                "turnover24h": str(last * base_volume),
                "market_data_provider": "OKX"
            }
        return tickers

    result = api_get(
        "/v5/market/tickers",
        {"category": "linear"}
    )

    return {
        item["symbol"]: item
        for item in result.get("list", [])
    }


def fetch_candles(symbol, interval):
    if config_provider() == "okx":
        okx_interval = {"60": "1H", "15": "15m"}.get(interval)
        if not okx_interval:
            raise ValueError(f"Unsupported OKX candle interval: {interval}")
        rows = okx_get(
            "/api/v5/market/candles",
            {
                "instId": to_okx_swap_id(symbol),
                "bar": okx_interval,
                "limit": 300
            }
        )
        # OKX returns newest first. Keep only completed candles, then
        # restore chronological order for the indicators.
        completed = [
            item for item in rows
            if len(item) >= 9 and item[8] == "1"
        ]
        candles = []
        for item in reversed(completed):
            candles.append({
                "time": int(item[0]),
                "open": float(item[1]),
                "high": float(item[2]),
                "low": float(item[3]),
                "close": float(item[4]),
                "volume": float(item[6])
            })
        return candles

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

    # Remove unfinished candle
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
    if len(values) < 60:
        return None

    macd_values = []

    for i in range(34, len(values)):
        sample = values[:i + 1]

        fast = calculate_ema(sample, 12)
        slow = calculate_ema(sample, 26)

        macd_values.append(fast - slow)

    signal = calculate_ema(macd_values, 9)

    if signal is None:
        return None

    current_macd = macd_values[-1]

    return {
        "macd": current_macd,
        "signal": signal,
        "histogram": current_macd - signal
    }


def calculate_atr(candles, period=14):
    if len(candles) < period + 1:
        return None

    ranges = []

    for i in range(1, len(candles)):
        current = candles[i]
        previous = candles[i - 1]

        tr = max(
            current["high"] - current["low"],
            abs(current["high"] - previous["close"]),
            abs(current["low"] - previous["close"])
        )

        ranges.append(tr)

    return sum(ranges[-period:]) / period


def analyze_market(symbol, config):
    h1 = fetch_candles(symbol, "60")
    m15 = fetch_candles(symbol, "15")

    if len(h1) < 200 or len(m15) < 200:
        return None

    h1_closes = [x["close"] for x in h1]
    m15_closes = [x["close"] for x in m15]

    fast_h1 = calculate_ema(
        h1_closes, config["ema_fast"]
    )

    slow_h1 = calculate_ema(
        h1_closes, config["ema_slow"]
    )

    fast_m15 = calculate_ema(
        m15_closes, config["ema_fast"]
    )

    slow_m15 = calculate_ema(
        m15_closes, config["ema_slow"]
    )

    rsi = calculate_rsi(
        m15_closes, config["rsi_period"]
    )

    macd = calculate_macd(m15_closes)
    atr = calculate_atr(m15)

    if any(x is None for x in (
        fast_h1, slow_h1,
        fast_m15, slow_m15,
        rsi, macd, atr
    )):
        return None

    volume_values = [
        x["volume"] for x in m15[-21:-1]
    ]

    if not volume_values:
        return None

    average_volume = sum(volume_values) / len(volume_values)
    current_volume = m15[-1]["volume"]

    volume_confirmed = current_volume > average_volume

    bullish = (
        fast_h1 > slow_h1
        and fast_m15 > slow_m15
        and rsi >= config["minimum_rsi_buy"]
        and macd["histogram"] > 0
        and volume_confirmed
    )

    bearish = (
        fast_h1 < slow_h1
        and fast_m15 < slow_m15
        and rsi <= config["maximum_rsi_sell"]
        and macd["histogram"] < 0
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
        "macd": macd["macd"],
        "macd_signal": macd["signal"],
        "macd_histogram": macd["histogram"],
        "atr": atr,
        "h1_trend": (
            "BULLISH" if fast_h1 > slow_h1
            else "BEARISH"
        ),
        "m15_trend": (
            "BULLISH" if fast_m15 > slow_m15
            else "BEARISH"
        ),
        "volume_confirmed": volume_confirmed,
        "signal": signal,
        "market_data_provider": config_provider().upper()
    }


def close_position(data, position, price, reason):
    direction = position["direction"]

    gross_pnl = (
        (price - position["entry_price"])
        * position["quantity"]
        * direction
    )

    exit_fee = price * position["quantity"] * FEE_RATE
    entry_fee = position.get("entry_fee", 0)

    net_pnl = gross_pnl - entry_fee - exit_fee

    data["balance"] += gross_pnl - exit_fee

    data["trades"].append({
        "symbol": position["symbol"],
        "action": "CLOSE",
        "entry_price": position["entry_price"],
        "exit_price": price,
        "quantity": position["quantity"],
        "gross_profit": round(gross_pnl, 4),
        "entry_fee": round(entry_fee, 4),
        "exit_fee": round(exit_fee, 4),
        "net_profit": round(net_pnl, 4),
        "reason": reason,
        "time": now(),
        "type": "PAPER"
    })

    data["positions"].remove(position)

    print(
        "POSITION CLOSED:",
        position["symbol"],
        reason,
        "NET P/L:",
        round(net_pnl, 2)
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

    if any(
        p["symbol"] == symbol
        for p in data["positions"]
    ):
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

    sl_distance = (
        atr * config["stop_loss_atr_multiplier"]
    )

    tp_distance = (
        atr * config["take_profit_atr_multiplier"]
    )

    risk_amount = (
        data["balance"]
        * config["risk_per_trade_pct"] / 100
    )

    quantity = risk_amount / sl_distance

    # Maximum 20% notional per position
    max_notional = data["balance"] * 0.20
    quantity = min(quantity, max_notional / price)

    if direction == 1:
        stop_loss = price - sl_distance
        take_profit = price + tp_distance
    else:
        stop_loss = price + sl_distance
        take_profit = price - tp_distance

    entry_fee = price * quantity * FEE_RATE

    if entry_fee >= data["balance"]:
        return

    position = {
        "symbol": symbol,
        "market_data_provider": result.get("market_data_provider", config_provider().upper()),
        "direction": direction,
        "entry_price": price,
        "quantity": quantity,
        "stop_loss": stop_loss,
        "take_profit": take_profit,
        "entry_fee": entry_fee,
        "time": now()
    }

    data["balance"] -= entry_fee
    data["positions"].append(position)

    data["trades"].append({
        "symbol": symbol,
        "market_data_provider": result.get("market_data_provider", config_provider().upper()),
        "action": signal,
        "entry_price": price,
        "quantity": quantity,
        "entry_fee": round(entry_fee, 4),
        "time": now(),
        "type": "PAPER"
    })

    print("PAPER TRADE OPENED:", symbol, signal)


def run_cycle():
    global _ACTIVE_CONFIG
    config = load_config()
    _ACTIVE_CONFIG = config

    if config.get("paper_trading_only") is not True:
        raise RuntimeError("PAPER TRADING ONLY MODE REQUIRED")

    data = load_data(config)
    data.pop("last_error", None)
    data["market_data_provider"] = config_provider().upper()

    print("=" * 50)
    print("BYBIT CRYPTO FUTURES AI BOT V2.0")
    print("MARKET DATA PROVIDER:", config_provider().upper())
    print("MODE: PAPER TRADING ONLY")
    print("BALANCE:", round(data["balance"], 2))
    print("=" * 50)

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
    print("PASSING TURNOVER FILTER:", len(candidates))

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
                    "| MACD:", round(result["macd_histogram"], 6),
                    "| SIGNAL:", result["signal"]
                )

        except (
            requests.RequestException,
            ValueError,
            KeyError,
            TypeError,
            RuntimeError
        ) as error:
            print("DATA ERROR:", symbol, str(error))

        time.sleep(REQUEST_DELAY)

    manage_positions(data, results)

    for result in results:
        open_position(data, result, config)

    save_data(data)

    print("=" * 50)
    print("ANALYZED MARKETS:", len(results))
    print("OPEN POSITIONS:", len(data["positions"]))
    print("TOTAL TRADES:", len(data["trades"]))
    print("FINAL BALANCE:", round(data["balance"], 2))
    print("CYCLE COMPLETED")
    print("=" * 50)


if __name__ == "__main__":
    try:
        run_cycle()
    except Exception as error:
        # Preserve a truthful state snapshot even when market data is blocked.
        try:
            config = load_config()
            data = load_data(config)
            data["last_error"] = str(error)[:1000]
            save_data(data)
        except Exception as save_error:
            print("STATE SAVE ERROR:", str(save_error))
        print("BOT CYCLE FAILED:", str(error))
        raise

