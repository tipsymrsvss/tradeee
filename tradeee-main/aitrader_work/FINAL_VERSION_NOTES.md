# Final package notes

This is a signal-only crypto scanner for KuCoin Spot and USDT linear Futures.

## Current scan policy
- Top 100 active USDT spot markets by 24h quote volume.
- Top 100 active USDT-settled linear perpetual markets by 24h quote volume.
- Scanner cadence: every 15 minutes.
- Spot: LONG only. Futures: LONG and SHORT.
- Score 80-100: HIGH. Score 70-79: LIMITED (maximum 3 per scan, suggested risk multiplier 0.25x). Below 70: reject.
- Hard gates: aligned 1h higher-timeframe bias, aligned 15m macro/EMA trend, structure confirmation, candle-close confirmation, ADX >= 20, relative volume >= 1.0x, ATR bounds, candle-size cap, and reward/risk >= 2.0.
- Score weights (100 total): HTF trend 12, EMA alignment/slope 8, macro trend 10, market structure 15, candle-close confirmation 10, RSI momentum 10, relative volume 10, ADX 10, volatility quality 5, candle body 5, reward/risk 5.

## News and learning
- News uses public Google News RSS and a transparent keyword-based sentiment heuristic. Severe negative headlines can veto a signal. This is not an LLM or a verified news classifier.
- Learning stores deduplicated backtest outcome statistics and writes a review report. It does not automatically rewrite or promote the live strategy.

## Important
- The project generates alerts only; it does not place exchange orders.
- A passing unit test suite does not establish profitability. Run fee/slippage-aware historical and out-of-sample tests before using alerts for real trades.
- Configure GitHub repository secrets `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` before expecting Telegram delivery.


## Integrated reliability and backtest update

- Live scanner market discovery now requires explicit Spot markets for Spot and linear USDT-settled swaps for Futures.
- Scanner delivery state is committed only after enabled alert destinations complete successfully; LIMITED signals outside the per-run cap remain eligible for later delivery.
- Spot and Futures scanner workflow steps are independent.
- Backtest portfolio accounting now sizes overlapping trades from equity at entry, limits concurrent positions and total open risk, and records portfolio-rejected candidates separately.
- LIMITED and negative-news risk multipliers are applied in portfolio sizing.
- Historical news snapshots are archived with first-observed timestamps; backtests exclude news not observable at signal time.
- Learning ignores portfolio-skipped trades, uses realized PnL when available, and refuses missing trade-report inputs by default.
- Hourly learning is gated on successful, complete Spot and Futures backtests.
- Automated unit tests cover portfolio risk caps, reduced LIMITED risk and historical-news anti-lookahead behavior.
