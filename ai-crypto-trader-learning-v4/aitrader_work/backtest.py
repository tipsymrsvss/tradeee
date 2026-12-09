
import argparse
import asyncio
import csv
import json
import math
import os
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

import ccxt.async_support as ccxt
import yaml


TIMEFRAME = "15m"
HIGHER_TIMEFRAME = "1h"
CACHE_DEFAULT = "market_data_cache.sqlite"


def utc_now_ms():
    return int(datetime.now(timezone.utc).timestamp() * 1000)


def timeframe_ms(timeframe):
    return {
        "15m": 15 * 60 * 1000,
        "1h": 60 * 60 * 1000,
    }[timeframe]


def load_config(path):
    with open(path, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f) or {}

    if "exchange" not in config:
        raise ValueError("Config is missing exchange section")

    return config


def setup_cache(path):
    conn = sqlite3.connect(path)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS candles (
            exchange TEXT NOT NULL,
            symbol TEXT NOT NULL,
            timeframe TEXT NOT NULL,
            timestamp INTEGER NOT NULL,
            open REAL,
            high REAL,
            low REAL,
            close REAL,
            volume REAL,
            PRIMARY KEY(exchange, symbol, timeframe, timestamp)
        )
    """)
    conn.commit()
    return conn


def read_cache(conn, exchange_id, symbol, timeframe, since, until):
    rows = conn.execute("""
        SELECT timestamp, open, high, low, close, volume
        FROM candles
        WHERE exchange=? AND symbol=? AND timeframe=?
          AND timestamp>=? AND timestamp<=?
        ORDER BY timestamp
    """, (exchange_id, symbol, timeframe, since, until)).fetchall()

    return [list(row) for row in rows]


def save_cache(conn, exchange_id, symbol, timeframe, candles):
    if not candles:
        return

    conn.executemany("""
        INSERT OR REPLACE INTO candles
        (exchange, symbol, timeframe, timestamp, open, high, low, close, volume)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, [
        (exchange_id, symbol, timeframe, *candle[:6])
        for candle in candles
    ])
    conn.commit()


async def fetch_history(
    exchange,
    symbol,
    timeframe,
    since,
    until,
    cache_conn,
    exchange_id,
    limit=1000,
):
    cached = read_cache(
        cache_conn, exchange_id, symbol, timeframe, since, until
    )

    step = timeframe_ms(timeframe)

    # Refresh the last two candles to avoid using an incomplete candle.
    cached_until = cached[-1][0] if cached else since
    cursor = max(since, cached_until - step * 2)

    downloaded = []

    while cursor <= until:
        batch = None
        last_error = None

        for attempt in range(5):
            try:
                batch = await exchange.fetch_ohlcv(
                    symbol,
                    timeframe,
                    since=cursor,
                    limit=limit,
                )
                last_error = None
                break

            except (
                ccxt.RateLimitExceeded,
                ccxt.RequestTimeout,
                ccxt.NetworkError,
                ccxt.ExchangeNotAvailable,
            ) as exc:
                last_error = exc
                wait = min(30, 2 ** attempt * 2)

                print(
                    f"[RETRY] {symbol} {timeframe}: "
                    f"{type(exc).__name__}; waiting {wait}s "
                    f"({attempt + 1}/5)",
                    flush=True,
                )
                await asyncio.sleep(wait)

        if last_error is not None:
            raise last_error

        if not batch:
            break

        downloaded.extend(batch)

        last_timestamp = batch[-1][0]
        next_cursor = last_timestamp + step

        if next_cursor <= cursor:
            break

        cursor = next_cursor

        if len(batch) < limit:
            break

        # Keep request frequency low to avoid KuCoin rate limits.
        await asyncio.sleep(0.35)

    if downloaded:
        save_cache(
            cache_conn, exchange_id, symbol, timeframe, downloaded
        )

    merged = {
        candle[0]: candle
        for candle in cached + downloaded
        if since <= candle[0] <= until
    }

    return [merged[t] for t in sorted(merged)]


def ema(values, period):
    if len(values) < period:
        return None

    multiplier = 2 / (period + 1)
    result = sum(values[:period]) / period

    for value in values[period:]:
        result = value * multiplier + result * (1 - multiplier)

    return result


def rsi(values, period=14):
    if len(values) <= period:
        return None

    gains = []
    losses = []

    for i in range(1, len(values)):
        change = values[i] - values[i - 1]
        gains.append(max(change, 0))
        losses.append(max(-change, 0))

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period

    if avg_loss == 0:
        return 100

    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))


def atr(candles, period=14):
    if len(candles) <= period:
        return None

    trs = []

    for i in range(1, len(candles)):
        high = candles[i][2]
        low = candles[i][3]
        previous_close = candles[i - 1][4]

        trs.append(max(
            high - low,
            abs(high - previous_close),
            abs(low - previous_close),
        ))

    return sum(trs[-period:]) / period


def make_signal(base, higher):
    closes = [c[4] for c in base]
    higher_closes = [c[4] for c in higher]

    if len(closes) < 220 or len(higher_closes) < 55:
        return None

    fast = ema(closes, 20)
    slow = ema(closes, 50)
    trend = ema(closes, 200)

    htf_fast = ema(higher_closes, 20)
    htf_slow = ema(higher_closes, 50)

    current_rsi = rsi(closes)
    current_atr = atr(base)

    if None in (
        fast, slow, trend, htf_fast, htf_slow,
        current_rsi, current_atr
    ):
        return None

    close = closes[-1]

    if close <= 0 or current_atr <= 0:
        return None

    long_condition = (
        close > trend
        and fast > slow
        and htf_fast > htf_slow
        and 50 <= current_rsi <= 70
    )

    short_condition = (
        close < trend
        and fast < slow
        and htf_fast < htf_slow
        and 30 <= current_rsi <= 50
    )

    if long_condition:
        return {
            "side": "LONG",
            "entry": close,
            "sl": close - current_atr * 1.8,
            "tp": close + current_atr * 3.0,
            "reason": "EMA trend + HTF confirmation + RSI",
        }

    if short_condition:
        return {
            "side": "SHORT",
            "entry": close,
            "sl": close + current_atr * 1.8,
            "tp": close - current_atr * 3.0,
            "reason": "EMA trend + HTF confirmation + RSI",
        }

    return None


def simulate_trade(
    symbol,
    side,
    entry,
    sl,
    tp,
    candles,
    start_index,
    fee,
    slippage,
    max_hold_bars,
    risk_amount,
):
    entry_slippage = entry * slippage

    if side == "LONG":
        actual_entry = entry + entry_slippage
        stop_distance = actual_entry - sl
    else:
        actual_entry = entry - entry_slippage
        stop_distance = sl - actual_entry

    if stop_distance <= 0:
        return None

    quantity = risk_amount / stop_distance
    exit_price = None
    exit_reason = "TIME"
    exit_index = min(
        len(candles) - 1,
        start_index + max_hold_bars,
    )

    for i in range(start_index + 1, exit_index + 1):
        high = candles[i][2]
        low = candles[i][3]

        if side == "LONG":
            if low <= sl:
                exit_price = sl
                exit_reason = "SL"
                exit_index = i
                break

            if high >= tp:
                exit_price = tp
                exit_reason = "TP"
                exit_index = i
                break

        else:
            if high >= sl:
                exit_price = sl
                exit_reason = "SL"
                exit_index = i
                break

            if low <= tp:
                exit_price = tp
                exit_reason = "TP"
                exit_index = i
                break

    if exit_price is None:
        exit_price = candles[exit_index][4]

    exit_slippage = exit_price * slippage

    if side == "LONG":
        actual_exit = exit_price - exit_slippage
        gross = (actual_exit - actual_entry) * quantity
    else:
        actual_exit = exit_price + exit_slippage
        gross = (actual_entry - actual_exit) * quantity

    fees = (
        abs(actual_entry * quantity) +
        abs(actual_exit * quantity)
    ) * fee

    net = gross - fees

    return {
        "symbol": symbol,
        "side": side,
        "entry": actual_entry,
        "exit": actual_exit,
        "sl": sl,
        "tp": tp,
        "quantity": quantity,
        "gross_pnl": gross,
        "fees": fees,
        "net_pnl": net,
        "result": exit_reason,
        "entry_time": datetime.fromtimestamp(
            candles[start_index][0] / 1000,
            timezone.utc,
        ).isoformat(),
        "exit_time": datetime.fromtimestamp(
            candles[exit_index][0] / 1000,
            timezone.utc,
        ).isoformat(),
    }


def market_matches(market, want_swap, quote):
    if market.get("active") is False:
        return False

    if market.get("quote") != quote:
        return False

    if want_swap:
        return (
            market.get("swap") is True
            and market.get("linear") is True
            and market.get("settle") == quote
        )

    return (
        market.get("spot") is True
        and not market.get("contract")
    )


async def get_symbols(exchange, config, args):
    quote = config.get("quote", "USDT")
    want_swap = bool(config.get("only_swap", False))

    if args.symbols:
        selected = []

        for symbol in args.symbols:
            market = exchange.markets.get(symbol)

            if market and market_matches(market, want_swap, quote):
                selected.append(symbol)
            else:
                print(
                    f"[WARN] {symbol}: wrong market type or unavailable; skipped"
                )

        return selected

    markets = [
        (symbol, market)
        for symbol, market in exchange.markets.items()
        if market_matches(market, want_swap, quote)
    ]

    if not args.all_markets and args.top <= 0:
        raise SystemExit(
            "Use --top 100 or --all-markets or provide --symbols"
        )

    if args.all_markets:
        return [symbol for symbol, _ in markets]

    tickers = await exchange.fetch_tickers()
    ranked = []

    for symbol, market in markets:
        ticker = tickers.get(symbol) or {}

        quote_volume = ticker.get("quoteVolume")
        if quote_volume is None:
            base_volume = ticker.get("baseVolume")
            last = ticker.get("last")
            if base_volume and last:
                quote_volume = base_volume * last

        if quote_volume is None:
            continue

        ranked.append((symbol, float(quote_volume)))

    ranked.sort(key=lambda item: item[1], reverse=True)

    return [symbol for symbol, _ in ranked[:args.top]]


def write_csv(path, trades):
    if not trades:
        print(f"[INFO] No trades to write: {path}")
        return

    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=list(trades[0].keys()),
        )
        writer.writeheader()
        writer.writerows(trades)


def calculate_summary(trades, capital):
    wins = [t for t in trades if t["net_pnl"] > 0]
    losses = [t for t in trades if t["net_pnl"] <= 0]

    gross_profit = sum(t["net_pnl"] for t in wins)
    gross_loss = abs(sum(t["net_pnl"] for t in losses))

    equity = capital
    peak = capital
    max_drawdown = 0

    for trade in trades:
        equity += trade["net_pnl"]
        peak = max(peak, equity)

        if peak > 0:
            drawdown = (peak - equity) / peak
            max_drawdown = max(max_drawdown, drawdown)

    profit_factor = (
        gross_profit / gross_loss
        if gross_loss > 0
        else 0
    )

    return {
        "trades": len(trades),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": (
            len(wins) / len(trades) * 100
            if trades else 0
        ),
        "net_pnl": sum(t["net_pnl"] for t in trades),
        "return_percent": (
            (equity / capital - 1) * 100
            if capital > 0 else 0
        ),
        "profit_factor": profit_factor,
        "max_drawdown_percent": max_drawdown * 100,
        "ending_capital": equity,
    }


async def run_backtest(args):
    config = load_config(args.config)
    ex_cfg = config["exchange"]

    exchange_id = ex_cfg.get("id", "kucoin")
    exchange_class = getattr(ccxt, exchange_id)

    exchange_options = {
        "enableRateLimit": True,
        "timeout": 30000,
        "options": {
            "defaultType": (
                "swap" if ex_cfg.get("only_swap", False)
                else "spot"
            )
        },
    }

    exchange = exchange_class(exchange_options)
    cache_conn = setup_cache(args.cache)

    try:
        await exchange.load_markets()

        symbols = await get_symbols(exchange, ex_cfg, args)

        if not symbols:
            raise SystemExit("No valid markets selected")

        print(
            f"[INFO] Selected {len(symbols)} "
            f"{'Futures' if ex_cfg.get('only_swap') else 'Spot'} markets",
            flush=True,
        )

        end_time = utc_now_ms()
        start_time = end_time - args.days * 24 * 60 * 60 * 1000

        all_trades = []

        for number, symbol in enumerate(symbols, 1):
            try:
                print(
                    f"[DATA] {symbol}: downloading 15m + 1h",
                    flush=True,
                )

                base = await fetch_history(
                    exchange,
                    symbol,
                    TIMEFRAME,
                    start_time,
                    end_time,
                    cache_conn,
                    exchange_id,
                )

                higher = await fetch_history(
                    exchange,
                    symbol,
                    HIGHER_TIMEFRAME,
                    start_time,
                    end_time,
                    cache_conn,
                    exchange_id,
                )

                if len(base) < 220 or len(higher) < 55:
                    print(
                        f"[WARN] {symbol}: insufficient history "
                        f"({len(base)} base, {len(higher)} HTF)",
                        flush=True,
                    )
                    continue

                symbol_trades = []
                index = 220

                while index < len(base) - 1:
                    current_time = base[index][0]

                    higher_index = -1
                    for j in range(len(higher)):
                        if higher[j][0] <= current_time:
                            higher_index = j
                        else:
                            break

                    if higher_index < 55:
                        index += 1
                        continue

                    signal = make_signal(
                        base[:index + 1],
                        higher[:higher_index + 1],
                    )

                    if signal:
                        risk_amount = args.capital * args.risk

                        trade = simulate_trade(
                            symbol=symbol,
                            side=signal["side"],
                            entry=signal["entry"],
                            sl=signal["sl"],
                            tp=signal["tp"],
                            candles=base,
                            start_index=index,
                            fee=args.fee,
                            slippage=args.slippage,
                            max_hold_bars=args.max_hold_bars,
                            risk_amount=risk_amount,
                        )

                        if trade:
                            symbol_trades.append(trade)

                            exit_time = datetime.fromisoformat(
                                trade["exit_time"]
                            ).timestamp() * 1000

                            while (
                                index < len(base) - 1
                                and base[index][0] <= exit_time
                            ):
                                index += 1
                            continue

                    index += 1

                all_trades.extend(symbol_trades)

                print(
                    f"[RESULT] {symbol}: {len(symbol_trades)} trades",
                    flush=True,
                )

            except Exception as exc:
                print(
                    f"[ERROR] {symbol}: {type(exc).__name__}: {exc}",
                    flush=True,
                )

            finally:
                if number % 10 == 0 or number == len(symbols):
                    print(
                        f"[PROGRESS] {number}/{len(symbols)} "
                        f"markets completed",
                        flush=True,
                    )

                # Respect exchange rate limits between markets.
                await asyncio.sleep(0.5)

        all_trades.sort(key=lambda t: t["entry_time"])

        output = args.output
        trades_path = f"{output}_trades.csv"
        summary_path = f"{output}_summary.json"

        write_csv(trades_path, all_trades)

        summary = calculate_summary(
            all_trades,
            args.capital,
        )

        summary.update({
            "markets_scanned": len(symbols),
            "days": args.days,
            "capital": args.capital,
            "market_type": (
                "Futures" if ex_cfg.get("only_swap")
                else "Spot"
            ),
        })

        with open(summary_path, "w", encoding="utf-8") as f:
            json.dump(summary, f, indent=2)

        print("\n========== BACKTEST SUMMARY ==========")
        print(json.dumps(summary, indent=2))
        print("======================================")

    finally:
        cache_conn.close()
        await exchange.close()


def parse_args():
    parser = argparse.ArgumentParser(
        description="Spot and Futures historical backtester"
    )

    parser.add_argument(
        "--symbols",
        nargs="+",
        help="Explicit market symbols",
    )
    parser.add_argument(
        "--top",
        type=int,
        default=0,
        help="Top N markets by quote volume",
    )
    parser.add_argument(
        "--all-markets",
        action="store_true",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=30,
    )
    parser.add_argument(
        "--fee",
        type=float,
        default=0.001,
    )
    parser.add_argument(
        "--slippage",
        type=float,
        default=0.0005,
    )
    parser.add_argument(
        "--capital",
        type=float,
        default=20,
    )
    parser.add_argument(
        "--risk",
        type=float,
        default=0.01,
    )
    parser.add_argument(
        "--max-hold-bars",
        type=int,
        default=96,
    )
    parser.add_argument(
        "--output",
        default="backtest",
    )
    parser.add_argument(
        "--cache",
        default=CACHE_DEFAULT,
    )
    parser.add_argument(
        "--config",
        default="config_spot.yaml",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=1,
        help="Compatibility option; requests are intentionally sequential",
    )

    args = parser.parse_args()

    if args.days < 1:
        parser.error("--days must be positive")

    if args.top < 0:
        parser.error("--top cannot be negative")

    if args.capital <= 0:
        parser.error("--capital must be positive")

    if not 0 < args.risk <= 0.1:
        parser.error("--risk must be between 0 and 0.1")

    if not 1 <= args.concurrency <= 5:
        parser.error("--concurrency must be between 1 and 5")

    if args.fee < 0 or args.slippage < 0:
        parser.error("Fee and slippage cannot be negative")

    if args.max_hold_bars < 1:
        parser.error("--max-hold-bars must be positive")

    return args


if __name__ == "__main__":
    arguments = parse_args()
    asyncio.run(run_backtest(arguments))
