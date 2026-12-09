"""Walk-forward, candle-based backtest for the configured scanner strategies.

Examples:
  python backtest.py --symbols BTC/USDT:USDT ETH/USDT:USDT --days 180
  python backtest.py --top 20 --days 365 --capital 1000 --risk 0.01

Entries occur at the next candle open. Fees and adverse slippage are charged on
both sides. If SL and TP are both touched in one candle, SL wins (conservative).
This is research tooling, not an execution simulator or profit guarantee.
"""
from __future__ import annotations
import argparse
import asyncio
import csv
import json
import math
import os
import sqlite3
from datetime import datetime, timezone
from typing import Any

import yaml
from registry import get_strategy
from market_context import historical_regime
from news_analysis import load_news_history, assess_symbol_at, apply_news_overlay

DAY_MS = 86_400_000


def tf_ms(tf: str) -> int:
    units = {"m": 60_000, "h": 3_600_000, "d": DAY_MS, "w": 604_800_000}
    if not isinstance(tf, str) or len(tf) < 2 or tf[-1] not in units:
        raise ValueError(f"Unsupported timeframe: {tf}")
    n = int(tf[:-1])
    if n <= 0:
        raise ValueError(f"Invalid timeframe: {tf}")
    return n * units[tf[-1]]


async def fetch_history(exchange: Any, symbol: str, timeframe: str, since: int,
                        until: int, limit: int = 1000,
                        cache_path: str = "market_data_cache.sqlite") -> list[list]:
    """Incremental OHLCV cache; refreshes the last two candles and fills forward."""
    step = tf_ms(timeframe)
    os.makedirs(os.path.dirname(cache_path) or ".", exist_ok=True)
    key = f"{exchange.id}|{symbol}|{timeframe}"
    with sqlite3.connect(cache_path) as db:
        db.execute("CREATE TABLE IF NOT EXISTS candles (cache_key TEXT, ts INTEGER, o REAL, h REAL, l REAL, c REAL, v REAL, PRIMARY KEY(cache_key, ts))")
        cached = db.execute(
            "SELECT ts,o,h,l,c,v FROM candles WHERE cache_key=? AND ts>=? AND ts<? ORDER BY ts",
            (key, since, until),
        ).fetchall()
        cursor = max(since, int(cached[-1][0]) - 2 * step) if cached else since
        rows = [list(r) for r in cached]
        while cursor < until:
            batch = await exchange.fetch_ohlcv(symbol, timeframe, since=cursor, limit=limit)
            if not batch:
                break
            fresh = [r for r in batch if len(r) >= 6 and int(r[0]) < until]
            if not fresh:
                break
            rows.extend(fresh)
            last_ts = max(int(r[0]) for r in fresh)
            next_cursor = last_ts + step
            if next_cursor <= cursor:
                raise RuntimeError(f"OHLCV pagination stalled for {symbol} {timeframe}")
            cursor = next_cursor
        unique = {int(r[0]): [int(r[0]), *[float(x) for x in r[1:6]]] for r in rows
                  if len(r) >= 6 and all(math.isfinite(float(x)) for x in r[:6])}
        result = [unique[k] for k in sorted(unique) if since <= k < until]
        db.executemany(
            "INSERT OR REPLACE INTO candles(cache_key,ts,o,h,l,c,v) VALUES(?,?,?,?,?,?,?)",
            [(key, *r) for r in result],
        )
        db.commit()
    return result




def make_trade(symbol: str, strategy: str, side: str, signal_candle: list,
               entry_bar: list, signal: dict, base_ms: int,
               fee: float, slippage: float, max_bars: int,
               candles: list[list], entry_index: int) -> dict:
    raw_entry = float(entry_bar[1])
    fill = raw_entry * (1 + slippage if side == "LONG" else 1 - slippage)
    signal_price = float(signal["price"])
    sl_dist = abs(signal_price - float(signal["stop_loss"]))
    tp_dist = abs(float(signal["take_profit"]) - signal_price)
    if fill <= 0 or sl_dist <= 0 or tp_dist <= 0:
        raise ValueError("Invalid entry or risk distances")
    sl = fill - sl_dist if side == "LONG" else fill + sl_dist
    tp = fill + tp_dist if side == "LONG" else fill - tp_dist

    exit_raw = None
    exit_ts = None
    outcome = "TIME_EXIT"
    end = min(len(candles), entry_index + max_bars)
    for bar in candles[entry_index:end]:
        hi, lo = float(bar[2]), float(bar[3])
        if side == "LONG":
            hit_sl, hit_tp = lo <= sl, hi >= tp
        else:
            hit_sl, hit_tp = hi >= sl, lo <= tp
        if hit_sl:  # conservative same-candle tie-break
            exit_raw, exit_ts, outcome = sl, int(bar[0]), "LOSS"
            break
        if hit_tp:
            exit_raw, exit_ts, outcome = tp, int(bar[0]), "WIN"
            break
    if exit_raw is None:
        last = candles[end - 1]
        exit_raw, exit_ts = float(last[4]), int(last[0])

    exit_fill = exit_raw * (1 - slippage if side == "LONG" else 1 + slippage)
    gross = ((exit_fill - fill) / fill if side == "LONG" else (fill - exit_fill) / fill)
    # Approximate quote-currency taker fees on both entry and exit notionals.
    net = gross - fee - fee * (exit_fill / fill)
    risk_fraction = sl_dist / fill
    if risk_fraction <= 0:
        raise ValueError("Non-positive stop distance")
    r_multiple = net / risk_fraction
    return {
        "symbol": symbol, "strategy": strategy, "side": side,
        "signal_time": datetime.fromtimestamp(signal_candle[0] / 1000, timezone.utc).isoformat(),
        "entry_time": datetime.fromtimestamp(entry_bar[0] / 1000, timezone.utc).isoformat(),
        "entry": round(fill, 12), "stop_loss": round(sl, 12), "take_profit": round(tp, 12),
        "exit_time": datetime.fromtimestamp(exit_ts / 1000, timezone.utc).isoformat(),
        "exit": round(exit_fill, 12), "outcome": outcome,
        "gross_return_pct": gross * 100, "net_return_pct": net * 100,
        "risk_pct": risk_fraction * 100, "r_multiple": r_multiple,
        "bars_held": max(1, int((exit_ts - entry_bar[0]) // base_ms) + 1),
        "confidence_score": signal.get("confidence_score"),
        "quality": signal.get("quality", "HIGH"),
        "suggested_risk_multiplier": float(signal.get("suggested_risk_multiplier", 1.0)),
        "regime": signal.get("regime"),
        "rsi": signal.get("rsi"),
        "vol_ratio": signal.get("vol_ratio"),
        "news_sentiment_band": signal.get("news_sentiment_band", "unknown"),
        "news_sentiment_score": signal.get("news_sentiment_score", 0),
        "news_count": signal.get("news_count", 0),
        "news_headlines": " | ".join(signal.get("news_headlines", [])),
        "reason": signal.get("reason", ""),
    }


def summarize(trades: list[dict], starting_capital: float, risk_pct: float,
              max_open_positions: int = 10, max_portfolio_risk: float = 0.05) -> dict:
    """Event-driven portfolio simulation with concurrent positions and risk caps.

    Risk cash for a position is fixed from realized equity at entry. Concurrent
    positions consume a shared open-risk budget; exits realize PnL in timestamp
    order. This is still a simplified OHLCV simulator, not exchange execution.
    """
    equity = float(starting_capital)
    peak = equity
    max_dd = 0.0
    wins = losses = breakeven = 0
    gross_profit = gross_loss = 0.0
    accepted = []
    open_positions = []
    equity_curve = []
    skipped = 0

    def realize_until(timestamp):
        nonlocal equity, peak, max_dd, wins, losses, breakeven, gross_profit, gross_loss
        due = [p for p in open_positions if p["exit_ts"] <= timestamp]
        due.sort(key=lambda p: (p["exit_ts"], p["trade"]["symbol"]))
        for pos in due:
            t = pos["trade"]
            equity += pos["pnl"]
            t["pnl_quote"] = round(pos["pnl"], 10)
            t["equity_after"] = round(equity, 10)
            peak = max(peak, equity)
            max_dd = max(max_dd, (peak - equity) / peak if peak > 0 else 0.0)
            equity_curve.append({"time": t["exit_time"], "equity": round(equity, 10)})
            if pos["pnl"] > 1e-12:
                wins += 1; gross_profit += pos["pnl"]
            elif pos["pnl"] < -1e-12:
                losses += 1; gross_loss += abs(pos["pnl"])
            else:
                breakeven += 1
            open_positions.remove(pos)

    ordered = sorted(trades, key=lambda t: (t["entry_time"], t["symbol"], t["strategy"]))
    for trade in ordered:
        entry_ts = datetime.fromisoformat(trade["entry_time"]).timestamp()
        realize_until(entry_ts)
        trade["portfolio_status"] = "SKIPPED"
        if len(open_positions) >= max_open_positions:
            trade["skip_reason"] = "max_open_positions"
            skipped += 1
            continue
        try:
            multiplier = float(trade.get("suggested_risk_multiplier", 1.0) or 1.0)
        except (TypeError, ValueError):
            multiplier = 1.0
        if not math.isfinite(multiplier):
            multiplier = 1.0
        multiplier = min(1.0, max(0.0, multiplier))
        applied_risk = risk_pct * multiplier
        current_open_risk = sum(p["risk_fraction"] for p in open_positions)
        if applied_risk <= 0 or current_open_risk + applied_risk > max_portfolio_risk + 1e-12:
            trade["skip_reason"] = "portfolio_risk_limit"
            skipped += 1
            continue
        risk_cash = equity * applied_risk
        pnl = risk_cash * float(trade["r_multiple"])
        exit_ts = datetime.fromisoformat(trade["exit_time"]).timestamp()
        if exit_ts < entry_ts:
            trade["skip_reason"] = "invalid_exit_before_entry"
            skipped += 1
            continue
        trade["portfolio_status"] = "ACCEPTED"
        trade["skip_reason"] = ""
        trade["equity_at_entry"] = round(equity, 10)
        trade["risk_pct_applied"] = round(applied_risk * 100, 6)
        trade["pnl_quote"] = round(pnl, 10)
        accepted.append(trade)
        open_positions.append({
            "exit_ts": exit_ts, "pnl": pnl, "risk_fraction": applied_risk, "trade": trade
        })

    realize_until(float("inf"))
    n = len(accepted)
    time_exits = sum(t.get("outcome") == "TIME_EXIT" for t in accepted)
    long_n = sum(t["side"] == "LONG" for t in accepted)
    short_n = n - long_n
    net_pnl = equity - starting_capital
    return {
        "trades": n, "candidate_trades": len(trades), "portfolio_skipped_trades": skipped,
        "wins": wins, "losses": losses, "breakeven": breakeven, "time_exits": time_exits,
        "win_rate_pct": wins / n * 100 if n else 0.0,
        "starting_capital": starting_capital, "ending_equity": equity,
        "net_profit": net_pnl, "net_return_pct": net_pnl / starting_capital * 100,
        "max_drawdown_pct": max_dd * 100,
        "profit_factor": gross_profit / gross_loss if gross_loss else (None if gross_profit == 0 else "Infinity"),
        "average_r": sum(float(t["r_multiple"]) for t in accepted) / n if n else 0.0,
        "average_net_trade_pct": sum(float(t["net_return_pct"]) for t in accepted) / n if n else 0.0,
        "long_trades": long_n, "short_trades": short_n,
        "long_win_rate_pct": (sum(float(t["pnl_quote"]) > 1e-12 for t in accepted if t["side"] == "LONG") / long_n * 100) if long_n else 0.0,
        "short_win_rate_pct": (sum(float(t["pnl_quote"]) > 1e-12 for t in accepted if t["side"] == "SHORT") / short_n * 100) if short_n else 0.0,
        "max_open_positions": max_open_positions,
        "max_portfolio_risk_pct": max_portfolio_risk * 100,
        "equity_curve": equity_curve,
    }


def parse_args():
    p = argparse.ArgumentParser(description="Backtest configured scanner strategies")
    p.add_argument("--symbols", nargs="+", help="CCXT symbols, e.g. BTC/USDT:USDT")
    p.add_argument("--top", type=int, default=0, help="Use top N liquid swap symbols when --symbols omitted")
    p.add_argument("--all-markets", action="store_true", help="Backtest every active linear USDT perpetual market")
    p.add_argument("--days", type=int, default=180)
    p.add_argument("--fee", type=float, default=0.0006, help="Taker fee per side; 0.0006 = 0.06%%")
    p.add_argument("--slippage", type=float, default=0.0002, help="Adverse slippage per fill")
    p.add_argument("--capital", type=float, default=1000.0)
    p.add_argument("--risk", type=float, default=0.01, help="Fraction of current equity risked per trade")
    p.add_argument("--max-hold-bars", type=int, default=96)
    p.add_argument("--max-open-positions", type=int, default=10)
    p.add_argument("--max-portfolio-risk", type=float, default=0.05,
                   help="Maximum combined open risk as a fraction of equity")
    p.add_argument("--news-history", default="news_history.json",
                   help="Timestamped news archive collected by the live scanner")
    p.add_argument("--output", default="backtest_results")
    p.add_argument("--cache", default="market_data_cache.sqlite", help="Incremental SQLite OHLCV cache")
    p.add_argument("--config", default="config.yaml", help="YAML config containing strategy and market settings")
    return p.parse_args()


async def run():
    args = parse_args()
    numeric_values = (args.capital, args.risk, args.fee, args.slippage, args.max_portfolio_risk)
    if not all(math.isfinite(float(x)) for x in numeric_values):
        raise SystemExit("Capital, risk, fee, slippage and portfolio risk must be finite numbers")
    if args.days < 1 or args.capital <= 0 or not 0 < args.risk <= 0.05:
        raise SystemExit("Use days>=1, capital>0 and risk between 0 and 0.05")
    if args.max_hold_bars < 1 or args.top < 0 or args.max_open_positions < 1:
        raise SystemExit("Use max-hold-bars>=1, max-open-positions>=1 and top>=0")
    if not 0 < args.max_portfolio_risk <= 0.25 or args.risk > args.max_portfolio_risk:
        raise SystemExit("max-portfolio-risk must be >0 and <=0.25, and >= per-trade risk")
    if not 0 <= args.fee < 0.1 or not 0 <= args.slippage < 0.1:
        raise SystemExit("Fee and slippage must be fractions between 0 and 0.1")
    import ccxt.async_support as ccxt
    with open(args.config, encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    ex_cfg, scfg = cfg.get("exchange", {}), cfg.get("scanner", {})
    exchange_id = ex_cfg.get("id", "kucoinfutures")
    if not hasattr(ccxt, exchange_id):
        raise SystemExit(f"Unknown CCXT exchange: {exchange_id}")
    options = {"defaultType": "swap"} if ex_cfg.get("only_swap", True) else {}
    exchange = getattr(ccxt, exchange_id)({"enableRateLimit": True, "options": options})
    timeframe, htf = scfg.get("timeframe", "15m"), scfg.get("htf_timeframe", "1h")
    base_ms, htf_ms = tf_ms(timeframe), tf_ms(htf) if htf else None
    until = exchange.milliseconds()
    since = until - args.days * DAY_MS
    strategy_entries = [(e["name"], get_strategy(e["name"]), e.get("params", {}))
                        for e in scfg.get("strategies", []) if e.get("name")]
    news_cfg = cfg.get("news", {}) or {}
    news_history = load_news_history(args.news_history) if news_cfg.get("enabled", True) else []
    news_market_coverage = "partial_archive" if news_history else "unavailable_no_historical_archive"
    archive_start = min((int(x.get("available_at", 0)) for x in news_history), default=None)
    historical_news_cfg = dict(news_cfg)
    if not news_history:
        # Do not label missing historical coverage as neutral sentiment.
        historical_news_cfg["enabled"] = False
    if not strategy_entries:
        raise SystemExit("No strategies configured in config.yaml")
    trades = []
    symbols_with_sufficient_history = 0
    symbols_insufficient_history = 0
    try:
        await exchange.load_markets()
        symbols = args.symbols or []
        if not symbols and (args.all_markets or args.top > 0):
            tickers = await exchange.fetch_tickers()
            ranked = []
            for sym, market in exchange.markets.items():
                if market.get("active") is False or market.get("quote") != ex_cfg.get("quote", "USDT"):
                    continue
                if ex_cfg.get("only_swap", True):
                    if not market.get("swap") or not market.get("linear") or market.get("settle") != ex_cfg.get("quote", "USDT"):
                        continue
                elif not market.get("spot"):
                    continue
                ticker = tickers.get(sym) or {}
                qv = ticker.get("quoteVolume") or ticker.get("turnover") or 0
                try: qv = float(qv)
                except (TypeError, ValueError): qv = 0
                if args.all_markets or qv >= float(ex_cfg.get("min_quote_volume_24h", 0)):
                    ranked.append((sym, qv))
            ranked.sort(key=lambda x: x[1], reverse=True)
            if args.all_markets:
                configured_cap = ex_cfg.get("max_symbols")
                selected = ranked if configured_cap is None else ranked[:max(0, int(configured_cap))]
            else:
                selected = ranked[:args.top]
            symbols = [x[0] for x in selected]
        if not symbols:
            raise SystemExit("Provide --symbols, --all-markets, or set --top to a positive number")

        # Explicit symbol lists are still constrained to the selected market type.
        valid_symbols = []
        for symbol in symbols:
            market = exchange.markets.get(symbol)
            if not market or market.get("active") is False or market.get("quote") != ex_cfg.get("quote", "USDT"):
                print(f"[WARN] Skipping invalid/inactive/wrong-quote symbol: {symbol}")
                continue
            if ex_cfg.get("only_swap", True):
                valid = bool(market.get("swap") and market.get("linear") and market.get("settle") == ex_cfg.get("quote", "USDT"))
            else:
                valid = bool(market.get("spot"))
            if valid:
                valid_symbols.append(symbol)
            else:
                print(f"[WARN] Skipping symbol outside configured market type: {symbol}")
        symbols = valid_symbols
        if not symbols:
            raise SystemExit("No valid symbols remain after market-type validation")

        for symbol in symbols:
            print(f"[DATA] {symbol}: downloading {timeframe}" + (f" + {htf}" if htf else ""))
            base = await fetch_history(exchange, symbol, timeframe, since - 250 * base_ms, until, cache_path=args.cache)
            higher = await fetch_history(exchange, symbol, htf, since - 250 * htf_ms, until, cache_path=args.cache) if htf and htf_ms else []
            # Keep only fully closed candles. Last row may still be forming.
            base = [r for r in base if r[0] + base_ms <= until]
            higher = [r for r in higher if r[0] + htf_ms <= until] if htf_ms else []
            if len(base) < 220 or (htf and len(higher) < 55):
                symbols_insufficient_history += 1
                print(f"[WARN] {symbol}: insufficient history ({len(base)} base, {len(higher)} HTF)")
                continue
            symbols_with_sufficient_history += 1
            for name, fn, params in strategy_entries:
                candidates = []
                busy_until_index = -1
                start_idx = max(220, next((i for i, r in enumerate(base) if r[0] >= since), 220))
                for i in range(start_idx, len(base) - args.max_hold_bars):
                    if i <= busy_until_index:
                        continue
                    signal_ts = base[i][0] + base_ms
                    # The strategy intentionally drops its last row (live forming candle).
                    base_window = base[:i + 1] + [base[i]]
                    h_window = None
                    if htf_ms:
                        h_closed = [r for r in higher if r[0] + htf_ms <= signal_ts]
                        if not h_closed:
                            continue
                        h_window = h_closed + [h_closed[-1]]
                    sig = fn(symbol, base_window, timeframe, h_window, htf, params)
                    if not sig:
                        continue
                    market_type = str(ex_cfg.get("market_type", "FUTURES" if ex_cfg.get("only_swap", True) else "SPOT")).upper()
                    if market_type == "SPOT" and sig.get("side") == "SHORT":
                        continue
                    signal_ts_sec = int(signal_ts / 1000)
                    if archive_start is None or signal_ts_sec < archive_start:
                        news_assessment = {"band": "unknown", "score": 0, "count": 0,
                                           "block": False, "headlines": []}
                        signal_news_cfg = dict(historical_news_cfg)
                        signal_news_cfg["enabled"] = False
                    else:
                        news_assessment = assess_symbol_at(symbol, news_history, signal_ts_sec,
                                                           enabled=bool(news_cfg.get("enabled", True)))
                        signal_news_cfg = historical_news_cfg
                    sig = apply_news_overlay(sig, news_assessment, signal_news_cfg)
                    if not sig:
                        continue
                    trade = make_trade(symbol, name, sig["side"], base[i], base[i + 1], sig,
                                       base_ms, args.fee, args.slippage, args.max_hold_bars,
                                       base, i + 1)
                    trade["market_type"] = market_type
                    trade.update(historical_regime(base, i, sig))
                    candidates.append(trade)
                    exit_ts = datetime.fromisoformat(trade["exit_time"]).timestamp() * 1000
                    busy_until_index = next((j for j in range(i + 1, len(base)) if base[j][0] >= exit_ts), len(base) - 1)
                trades.extend(candidates)
    finally:
        await exchange.close()

    trades.sort(key=lambda t: (t["entry_time"], t["symbol"], t["strategy"]))
    summary = summarize(trades, args.capital, args.risk,
                        max_open_positions=args.max_open_positions,
                        max_portfolio_risk=args.max_portfolio_risk)
    summary["tested_days"] = args.days
    summary["symbols_requested"] = args.symbols if args.symbols else (f"top {ex_cfg.get('max_symbols')} liquid {ex_cfg.get('market_type', 'FUTURES')} USDT markets" if args.all_markets and ex_cfg.get("max_symbols") is not None else (f"all active {ex_cfg.get('market_type', 'FUTURES')} USDT markets" if args.all_markets else f"top {args.top} liquid markets"))
    summary["market_type"] = ex_cfg.get("market_type", "FUTURES" if ex_cfg.get("only_swap", True) else "SPOT")
    summary["symbols_scanned"] = len(symbols) if "symbols" in locals() else 0
    summary["symbols_with_sufficient_history"] = symbols_with_sufficient_history
    summary["symbols_insufficient_history"] = symbols_insufficient_history
    summary["history_coverage_pct"] = (
        symbols_with_sufficient_history / len(symbols) * 100 if symbols else 0.0
    )
    summary["timeframe"] = timeframe
    summary["higher_timeframe"] = htf
    summary["fee_per_side"] = args.fee
    summary["slippage_per_fill"] = args.slippage
    summary["risk_per_trade"] = args.risk
    summary["news_history_file"] = args.news_history
    summary["news_historical_coverage"] = news_market_coverage
    summary["news_archive_items"] = len(news_history)
    summary["news_archive_first_seen_utc"] = (
        datetime.fromtimestamp(archive_start, timezone.utc).isoformat() if archive_start else None
    )
    summary["news_note"] = (
        "Partial archive only: news was applied only after the first archived observation and only when publisher and first-observed times were no later than signal time. Earlier signals have unknown news context."
        if news_history else
        "No timestamped news archive was available; historical news context is unknown and no historical news overlay was applied."
    )
    summary["portfolio_model"] = "event-driven realized-equity simulator; max concurrent positions and combined open-risk cap; no mark-to-market intrabar equity"
    os.makedirs(os.path.dirname(args.output) or ".", exist_ok=True)
    csv_path, json_path = args.output + "_trades.csv", args.output + "_summary.json"
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
        if trades:
            writer = csv.DictWriter(f, fieldnames=list(trades[0].keys()))
            writer.writeheader(); writer.writerows(trades)
        else:
            f.write("symbol,strategy,side,entry_time,exit_time,outcome,pnl_quote\n")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    if not trades:
        print("No trades generated. Reports were written; expand history/symbols or review strategy filters.")
    print("\n========== BACKTEST SUMMARY ==========")
    for key in ("trades", "wins", "losses", "time_exits", "win_rate_pct", "starting_capital",
                "ending_equity", "net_profit", "net_return_pct", "max_drawdown_pct", "profit_factor",
                "average_r", "portfolio_skipped_trades", "long_trades", "short_trades", "long_win_rate_pct", "short_win_rate_pct"):
        if key in summary:
            val = summary[key]
            print(f"{key}: {val:.2f}" if isinstance(val, float) else f"{key}: {val}")
    print(f"Saved: {csv_path} and {json_path}")


if __name__ == "__main__":
    asyncio.run(run())
