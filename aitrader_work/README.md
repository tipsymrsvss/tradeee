# AI Crypto Trader — Spot + Futures Self-Review Edition

This is a signal-only research system for KuCoin. It scans the 100 highest-24h-quote-volume active USDT spot pairs and the 100 highest-volume active USDT-settled linear perpetual markets, separately. It also runs an hourly historical review over those configured universes.

## Final strict signal filters (high strictness + limited fallback)

The live strategy uses a transparent 100-point score with these weights: HTF trend 12, EMA alignment/slope 8, macro trend 10, market structure 15, candle-close confirmation 10, RSI momentum 10, relative volume 10, ADX 10, volatility quality 5, candle-body quality 5, and reward/risk 5. Missing evidence receives zero points. A high total cannot bypass hard gates. A score of **80–100** is HIGH quality. Scores from **70–79** are marked LIMITED; no more than **3 LIMITED signals per market scan** are sent, ranked by score. LIMITED alerts carry a suggested risk multiplier of **0.25x** normal risk. Scores below 70 are rejected. The scanner itself only publishes signals; it
never places orders or enforces account risk sizing.

Hard gates apply even to LIMITED signals: higher-timeframe and macro trend alignment, EMA direction/slope, price-structure confirmation, candle-close location, minimum ADX 20, minimum relative volume 1.0x, ATR bounds, no oversized signal candle, and a minimum 1:2 reward/risk target.
Spot is LONG-only; futures may be LONG or SHORT. The 15-minute workflow sends a separate
Telegram heartbeat for spot and futures even when no signal is found. These stricter
filters are a testable design, not a guarantee of profitability; validate them with
fee/slippage-aware backtests and out-of-sample data before relying on them.

## What runs

- **Live scanner:** GitHub Actions schedule every 15 minutes. It checks spot and futures
  independently. Spot produces LONG setups only; futures can produce LONG and SHORT setups.
- **Hourly self-review:** every hour, backtests the configured top 100 spot pairs and top 100 linear
  USDT perpetuals over a rolling 30-day window. Manually dispatch the workflow with 30 or
  90 days to choose the historical window.
- **Reports:** each market type gets a CSV of simulated trades and a JSON performance
  summary. Metrics include trades, wins, losses, breakeven, win rate, net return, ending
  equity, profit factor, maximum drawdown, average R, and long/short statistics.
- **Learning memory:** `learn_from_backtest.py` analyzes recurring loss patterns by market
  type, direction, trend regime, RSI band, and volume band. It accumulates observations in
  `learning_memory.json` and writes `hourly_learning_report.md`; the workflow commits the
  memory so later runs can compare with prior observations.

## Important: what “learning” means here

The system now has persistent statistical memory of losing conditions. It does **not**
automatically rewrite its strategy after a loss. That is intentional: changing parameters
based on the same data used to judge them causes overfitting and can make performance
worse. A later validated-learning stage should propose candidate filters/parameters,
train on one historical segment, and accept changes only if they improve a separate
out-of-sample segment and remain better in walk-forward tests. The existing memory is the
first evidence-collection layer, not proof that the system has human-like understanding.

## Install and run locally

```bash
pip install -r requirements.txt
python scanner.py
```

For GitHub Actions, configure `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` repository
secrets. The scanner sends signals/logs to Telegram. It does not place orders and does not
need exchange API keys for public OHLCV market data.

## Manual backtests

```bash
# All active spot pairs, 30 days
python backtest.py --all-markets --days 30 --capital 20 --config config_spot.yaml --output spot_test

# All active USDT perpetual futures, 90 days
python backtest.py --all-markets --days 90 --capital 20 --config config_futures.yaml --output futures_test
```

The candle-level simulation uses closed candles, next-candle-open entries, taker fees,
adverse slippage, conservative stop-first handling if SL and TP are touched in one candle,
and a maximum holding period. It does not fully model funding, liquidation, order-book
liquidity, partial fills, market impact, or portfolio-wide correlated exposure. Spot shorts
are excluded. Backtest returns are not live-profit forecasts.

## Practical limits

“All markets” means every active market returned by the exchange API that matches the
configured USDT spot or USDT linear perpetual criteria at the time of discovery. It does
not mean every token in existence. Some new, delisted, inactive, unsupported, illiquid, or
historically incomplete markets may be unavailable. Scanning and especially downloading
30/90 days for every symbol can exceed a hosted runner's time budget or exchange rate
limits. If that happens, split the universe into batches or add a persistent OHLCV cache;
do not silently reduce the market universe and claim full coverage.

## Workflows

- `Crypto Market Scanner`: every 15 minutes, all spot + futures markets.
- `Hourly All-Market Backtest and Learning Review`: hourly, both market types, 30-day
  default; manual run supports 30 or 90 days.
- `Python Tests`: syntax and unit tests.
- `Historical Backtest` / `Rolling All-Market Backtest`: retained as manual/legacy tools.

## Historical learning and hourly self-review (v4)

The hourly workflow runs separate 30-day rolling backtests for the top 100 USDT spot markets and top 100 linear USDT perpetual markets. Manual runs may choose 30, 90 or 180 days. The live scanner runs both market types every 15 minutes.

The backtester stores OHLCV candles in `market_data_cache.sqlite`. GitHub Actions restores the previous cache and saves the updated cache after each run, so later hourly runs refresh recent candles rather than intentionally downloading the entire history again. The cache is also attached to the workflow artifact for inspection/recovery.

Each trade is tagged with the market type, direction, historical trend regime, volatility regime, RSI band and volume band. `learn_from_backtest.py` deduplicates trades across repeated rolling-window backtests (and excludes the newest candles that cannot yet complete the configured maximum holding period), accumulates outcome statistics, identifies recurring weak/strong contexts, and writes:

- `learning_memory.json`: persistent, cumulative observations keyed by market/context.
- `hourly_learning_report.md`: readable hourly review and hypotheses for future strategy tests.

Important distinction: this is transparent statistical learning and hypothesis generation, not an unconstrained self-modifying AI. It does not silently change live strategy parameters. A discovered weak pattern is a candidate filter, not proof of causation. Any candidate must be evaluated on a later unseen time window against the unchanged strategy, including fees/slippage and drawdown, before promotion. The current implementation does not yet automatically promote a candidate strategy.

All-market hourly backtests can still hit exchange API limits or the 55-minute GitHub Actions job limit. If a market batch fails, its summary artifact may be absent; inspect the workflow logs and do not treat a partial run as a complete universe-wide result. Spot and futures reports are separate.

## News risk overlay

The scanner now fetches recent public headlines from Google News RSS (no API key), caches them for 10 minutes, scores headlines with a transparent keyword lexicon, and matches coin-specific plus broad macro/security headlines. Severe negative events (for example, a reported exploit, hack, depeg, insolvency or crash) can veto an otherwise valid technical signal. News can only adjust an existing signal's score by a small bounded amount; positive headlines cannot create a trade. Negative news also reduces the suggested risk multiplier. This is a heuristic risk filter, not a verified financial-news classifier; headlines may be incomplete, duplicated, misleading or late. If feeds fail, the scanner continues in degraded/neutral mode and logs the feed status rather than claiming news was checked successfully.

News settings live under `news:` in `config_spot.yaml` and `config_futures.yaml`. The overlay is enabled by default, with severe-negative blocking enabled, HIGH score 80, LIMITED score 70 and LIMITED risk multiplier 0.25.

## Learning limits

`learn_from_backtest.py` keeps deduplicated outcome statistics by market, side, trend, volatility, RSI, volume and (when supplied by a trade report) `news_sentiment_band`. The current historical backtest does not contain historical news snapshots, and this project currently generates alerts rather than submitting/managing exchange orders. Therefore it cannot honestly claim to have learned whether a live news headline caused a winning or losing trade. News-outcome learning becomes active only after a trade-result feed/report includes the news band captured at entry and the realized net PnL/R multiple. The learning process remains advisory: no parameter is auto-promoted without out-of-sample validation.
