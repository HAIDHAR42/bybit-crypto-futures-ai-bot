# Bybit Crypto Futures AI Bot — Seven-Agent Paper Edition

**Safety mode: PAPER TRADING ONLY.** The bot does not submit exchange orders and has no real-execution path.

## Seven-agent architecture

1. **Prices Agent** — obtains public USDT perpetual instruments, 24-hour turnover, and completed H4/H1/M15/M5 candles.
2. **Research Agent** — calculates EMA trend, RSI, MACD, ATR, swing highs/lows, BOS/CHOCH, liquidity sweeps, heuristic order-block zones, and fair-value gaps.
3. **Signals Agent** — aligns H4/H1 bias, checks H1/M15 structure, momentum and volume context, and requires an M5 engulfing confirmation before BUY/SELL.
4. **Sizing Agent** — calculates risk cash, quantity, ATR stop-loss, ATR take-profit, notional cap, and risk/reward.
5. **Orders Agent** — writes simulated paper positions only; it rejects any configuration where `paper_trading_only` is not true.
6. **Trade Agent** — calculates open-position unrealized P/L and the existing paper stop-loss/take-profit management.
7. **Reports Agent** — records scan totals, confirmed signals, new positions, balance, and unrealized P/L in `paper_data.json`.

## Entry framework

- H4: directional EMA bias.
- H1: directional bias and market structure.
- M15: RSI/MACD, liquidity sweep, BOS/CHOCH, order-block/FVG context and ATR.
- M5: completed-candle engulfing confirmation.
- Risk: 1% of available balance per trade, 20% maximum notional per position, ATR SL/TP at 1.5x/3x (minimum 1:2 reward/risk), maximum 5 open positions.

Order-block and FVG identification are rule-based heuristics, not guaranteed institutional order-flow detection. Signals can be rare because the bot requires multiple confirmations.

## Market data

The test branch uses OKX public market-data endpoints because Bybit returned HTTP 403 from the GitHub Actions runner. The strategy and paper account remain labelled as the Bybit bot; the current data provider is OKX.

## Running tests

```bash
python -m py_compile bot.py agents.py tests/test_agents.py
python -m unittest discover -s tests -v
python bot.py
```

The GitHub Actions workflow runs the test suite before scanning and saves `paper_data.json` to the same test branch. The five-minute scheduled trigger on GitHub Actions only runs from the repository's default branch; the test branch is currently exercised by push and manual workflow runs until the tested changes are merged.
