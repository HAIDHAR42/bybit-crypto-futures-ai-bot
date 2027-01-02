
import json
import os
import time
import requests
from datetime import datetime, timezone
from agents import PricesAgent, ResearchAgent, SignalsAgent, SizingAgent, OrdersAgent, TradeAgent, ReportsAgent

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


def is_crypto_perpetual_symbol(symbol):
    """Exclude commodity/metal-linked tickers from the crypto-only scanner."""
    base = str(symbol).upper()
    if base.endswith("USDT"):
        base = base[:-4]
    excluded = set(_ACTIVE_CONFIG.get("excluded_non_crypto_bases", [
        "XAU", "XAG", "XCU", "XPT", "XPD", "GOLD", "SILVER",
        "COPPER", "WTI", "BRENT", "OIL"
    ]))
    return base not in excluded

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
            and is_crypto_perpetual_symbol(
                item["instId"].replace("-", "").replace("SWAP", "")
            )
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
                and is_crypto_perpetual_symbol(item.get("symbol", ""))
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
        okx_interval = {"240": "4H", "60": "1H", "15": "15m", "5": "5m"}.get(interval)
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
    # Prices Agent: obtain completed H4/H1/M15/M5 candles.
    h4 = PricesAgent.candles(fetch_candles, symbol, "240")
    h1 = PricesAgent.candles(fetch_candles, symbol, "60")
    m15 = PricesAgent.candles(fetch_candles, symbol, "15")
    m5 = PricesAgent.candles(fetch_candles, symbol, "5")
    if min(len(h4), len(h1), len(m15), len(m5)) < 200:
        return None

    # Research Agent: trend, structure, liquidity, OB, FVG, momentum and ATR.
    research = ResearchAgent.analyze(h4, h1, m15, m5, config)
    if not research:
        return None

    # Signals Agent: only confirmed M5 engulfing with aligned higher-timeframe bias.
    signal, score, reasons = SignalsAgent.decide(research, config)
    return {
        "symbol": symbol,
        "price": research["m5_price"],
        "rsi": research["rsi"],
        "macd": research["macd"]["line"],
        "macd_signal": research["macd"]["signal"],
        "macd_histogram": research["macd"]["histogram"],
        "atr": research["atr"],
        "h4_trend": research["h4_trend"],
        "h1_trend": research["h1_trend"],
        "h1_structure": research["h1_structure"],
        "m15_structure": research["m15_structure"],
        "liquidity_sweep": research["liquidity_sweep"],
        "order_block": research["order_block"],
        "fvg": research["fvg"],
        "m5_engulfing": research["m5_engulfing"],
        "signal": signal,
        "score": score,
        "reasons": reasons,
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
        position["unrealized_pnl"] = round(
            TradeAgent.unrealized(position, price), 4
        )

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
    if result.get("score", 0) < config.get("minimum_score", 70):
        return
    plan = SizingAgent.plan(data["balance"], {
        "m5_price": result["price"],
        "atr": result["atr"]
    }, result["signal"], config)
    if not plan:
        return
    opened = OrdersAgent.paper_open(
        data, result["symbol"], plan, config, config_provider().upper()
    )
    if opened:
        print(
            "PAPER TRADE OPENED:", result["symbol"], result["signal"],
            "| SCORE:", result["score"],
            "| R:R:", round(plan["risk_reward"], 2),
            "| RISK USD:", round(plan["risk_cash"], 2)
        )


def add_activity(data, agent, message, level="info", symbol=None):
    """Persist truthful agent events from the current paper-trading cycle."""
    events = data.setdefault("agent_activity", [])
    events.append({"time": now(), "agent": agent, "message": str(message)[:240], "level": level, "symbol": symbol})
    data["agent_activity"] = events[-80:]


def run_cycle():
    global _ACTIVE_CONFIG
    config = load_config()
    _ACTIVE_CONFIG = config

    if config.get("paper_trading_only") is not True:
        raise RuntimeError("PAPER TRADING ONLY MODE REQUIRED")

    data = load_data(config)
    data.pop("last_error", None)
    data["market_data_provider"] = config_provider().upper()
    data["scanner_results"] = []
    add_activity(data, "Prices", "Connecting to OKX and loading USDT perpetual markets.")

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
    add_activity(data, "Prices", f"Loaded {len(symbols)} markets; {len(candidates)} passed turnover filter.")
    add_activity(data, "Research", "Beginning H4, H1, M15 and M5 analysis.")

    results = []

    for index, symbol in enumerate(candidates, 1):
        # Keep each candidate's own 24h turnover for correct setup ranking.
        ticker = tickers.get(symbol) or {}
        turnover = float(ticker.get("turnover24h", 0))

        try:
            result = analyze_market(symbol, config)

            if result:
                result["turnover_24h_usd"] = turnover
                results.append(result)
                data["scanner_results"].append({"symbol": symbol, "price": result["price"], "signal": result["signal"], "score": result["score"], "h4_trend": result["h4_trend"], "h1_trend": result["h1_trend"], "rsi": result["rsi"], "reason": "; ".join(result["reasons"][:3]) or "Entry confirmation incomplete", "time": now()})

                print(
                    f"[{index}/{len(candidates)}]",
                    symbol,
                    "| RSI:", round(result["rsi"], 2),
                    "| H4:", result["h4_trend"],
                    "| H1:", result["h1_trend"],
                    "| H1 STRUCTURE:", result["h1_structure"]["trend"],
                    "| M15 STRUCTURE:", result["m15_structure"]["trend"],
                    "| M5 CONFIRM:", result["m5_engulfing"],
                    "| MACD:", round(result["macd_histogram"], 6),
                    "| SIGNAL:", result["signal"]
                )
                add_activity(data, "Signals", symbol + ": " + result["signal"] + " score " + str(result["score"]) + "; " + ("; ".join(result["reasons"][:2]) or "confirmation incomplete"), "success" if result["signal"] in ("BUY", "SELL") else "info", symbol)

        except (
            requests.RequestException,
            ValueError,
            KeyError,
            TypeError,
            RuntimeError
        ) as error:
            print("DATA ERROR:", symbol, str(error))
            add_activity(data, "Prices", symbol + ": data/analyzer error: " + str(error), "warning", symbol)

        time.sleep(REQUEST_DELAY)

    add_activity(data, "Research", "Research completed for " + str(len(results)) + " markets with usable multi-timeframe data.")
    manage_positions(data, results)
    add_activity(data, "Trade", "Managed " + str(len(data["positions"])) + " open paper positions.")

    # Daily equity baseline is persisted in UTC. Existing positions continue
    # to be managed even when the daily loss circuit breaker blocks new entries.
    utc_day = datetime.now(timezone.utc).date().isoformat()
    current_equity = data["balance"] + sum(
        p.get("unrealized_pnl", 0) for p in data["positions"]
    )
    if data.get("daily_guard_date") != utc_day:
        data["daily_guard_date"] = utc_day
        data["daily_starting_equity"] = current_equity

    guard = ReportsAgent.daily_loss_guard(
        data["balance"],
        data["positions"],
        data.get("daily_starting_equity", current_equity),
        config.get("daily_loss_limit_pct", 3.0)
    )
    data["daily_guard"] = guard
    print(
        "DAILY LOSS GUARD:", "BLOCK NEW TRADES" if guard["blocked"] else "CLEAR",
        "| DAILY P/L:", guard["daily_pnl"],
        "| DAILY LOSS %:", guard["daily_loss_pct"]
    )

    # Rank eligible signals so the bot chooses the strongest setups first,
    # rather than whichever symbol happened to appear first alphabetically.
    ranked_entries = sorted(
        (
            item for item in results
            if item.get("signal") in ("BUY", "SELL")
            and item.get("score", 0) >= config.get("minimum_score", 70)
        ),
        key=lambda item: (
            item.get("score", 0),
            item.get("turnover_24h_usd", 0)
        ),
        reverse=True
    )
    print("RANKED ELIGIBLE ENTRIES:", len(ranked_entries))
    add_activity(data, "Sizing", "Risk sizing reviewed " + str(len(ranked_entries)) + " eligible setup(s); position cap and TP/SL rules applied.")
    for rank, item in enumerate(ranked_entries[:10], 1):
        print(
            "TOP SETUP", rank, item["symbol"],
            "|", item["signal"], "| SCORE:", item["score"],
            "| 24H TURNOVER USD:", round(item.get("turnover_24h_usd", 0), 2)
        )

    opened_before = len(data["positions"])
    if not guard["blocked"]:
        for result in ranked_entries:
            open_position(data, result, config)
    else:
        print("Daily loss limit reached; no new paper positions will be opened.")
    opened_count = len(data["positions"]) - opened_before

    add_activity(data, "Orders", "Paper-only order stage complete; " + str(opened_count) + " new position(s) opened this cycle.")
    report = ReportsAgent.snapshot(
        data, len(results),
        sum(1 for item in results if item["signal"] in ("BUY", "SELL")),
        opened_count
    )
    data["latest_report"] = report
    add_activity(data, "Reports", "Cycle report: " + str(len(results)) + " markets analyzed, " + str(report["buy_sell_signals"]) + " signals, " + str(opened_count) + " new positions; daily guard " + ("BLOCKED" if guard["blocked"] else "CLEAR") + ".")
    data["agent_status"] = {
        "Prices": "completed", "Research": "completed",
        "Signals": "completed", "Sizing": "completed",
        "Orders": "paper-only", "Trade": "completed", "Reports": "completed"
    }

    save_data(data)

    print("=" * 50)
    print("SEVEN AGENTS: Prices | Research | Signals | Sizing | Orders | Trade | Reports")
    print("ANALYZED MARKETS:", len(results))
    print("CONFIRMED SIGNALS:", report["buy_sell_signals"])
    print("NEW PAPER POSITIONS:", report["new_positions"])
    print("OPEN POSITIONS:", len(data["positions"]))
    print("TOTAL TRADES:", len(data["trades"]))
    print("FINAL BALANCE:", round(data["balance"], 2))
    print("DAILY LOSS GUARD:", "BLOCKED" if data["daily_guard"]["blocked"] else "CLEAR")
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

