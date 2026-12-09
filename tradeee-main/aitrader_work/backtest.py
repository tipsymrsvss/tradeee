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
        if hit_sl:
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
    
# ... (بقیه کد backtest.py که در پیام قبلی بود، اینجا قرار می‌گیره — خط‌های parse_args و run)
