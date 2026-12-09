
"""Walk-forward, candle-based backtest for configured scanner strategies.

Entries occur at the next candle open.
Fees and adverse slippage are charged on both sides.
If SL and TP are both touched in one candle, SL wins.
Stop gaps are filled at the worse candle open.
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
from typing import Any, Optional

import yaml

from registry import get_strategy
from market_context import historical_regime
from news_analysis import (
    load_news_history,
    assess_symbol_at,
    apply_news_overlay,
)

DAY_MS = 86_400_000


def finite_float(value: Any, default: Optional[float] = None) -> Optional[float]:
    try:
        result = float(value)
        if math.isfinite(result):
            return result
    except (TypeError, ValueError):
        pass
    return default


def tf_ms(tf: str) -> int:
    units = {
        "m": 60_000,
        "h": 3_600_000,
        "d": DAY_MS,
        "w": 604_800_000,
    }

    if not isinstance(tf, str) or len(tf) < 2 or tf[-1] not in units:
        raise ValueError(f"Unsupported timeframe: {tf}")

    try:
        number = int(tf[:-1])
    except ValueError as exc:
        raise ValueError(f"Invalid timeframe: {tf}") from exc

    if number <= 0:
        raise ValueError(f"Invalid timeframe: {tf}")

    return number * units[tf[-1]]


def normalize_candle(row: Any) -> Optional[list]:
    if not isinstance(row, (list, tuple)) or len(row) < 6:
        return None

    timestamp = finite_float(row[0])
    open_price = finite_float(row[1])
    high = finite_float(row[2])
    low = finite_float(row[3])
    close = finite_float(row[4])
    volume = finite_float(row[5])

    values = (
        timestamp,
        open_price,
        high,
        low,
        close,
        volume,
    )

    if any(value is None for value in values):
        return None

    timestamp = int(timestamp)

    if timestamp < 0:
        return None

    if min(open_price, high, low, close) <= 0:
        return None

    if volume < 0:
        return None

    if high < max(open_price, close, low):
        return None

    if low > min(open_price, close, high):
        return None

    return [
        timestamp,
        float(open_price),
        float(high),
        float(low),
        float(close),
        float(volume),
    ]


def normalize_candles(rows: Any) -> list[list]:
    if not isinstance(rows, list):
        return []

    unique = {}

    for row in rows:
        candle = normalize_candle(row)

        if candle is not None:
            unique[candle[0]] = candle

    return [
        unique[timestamp]
        for timestamp in sorted(unique)
    ]


async def fetch_history(
    exchange: Any,
    symbol: str,
    timeframe: str,
    since: int,
    until: int,
    limit: int = 1000,
    cache_path: str = "market_data_cache.sqlite",
) -> list[list]:
    """Incremental OHLCV cache with last-candle refresh."""

    step = tf_ms(timeframe)

    if since >= until:
        return []

    if limit < 1:
        raise ValueError("OHLCV limit must be positive")

    os.makedirs(
        os.path.dirname(cache_path) or ".",
        exist_ok=True,
    )

    key = f"{exchange.id}|{symbol}|{timeframe}"

    with sqlite3.connect(cache_path, timeout=30) as db:

        db.execute(
            """
            CREATE TABLE IF NOT EXISTS candles (
                cache_key TEXT,
                ts INTEGER,
                o REAL,
                h REAL,
                l REAL,
                c REAL,
                v REAL,
                PRIMARY KEY(cache_key, ts)
            )
            """
        )

        cached = db.execute(
            """
            SELECT ts,o,h,l,c,v
            FROM candles
            WHERE cache_key=? AND ts>=? AND ts<?
            ORDER BY ts
            """,
            (key, since, until),
        ).fetchall()

        rows = [
            list(row)
            for row in cached
        ]

        if cached:
            cursor = max(
                since,
                int(cached[-1][0]) - 2 * step,
            )
        else:
            cursor = since

        pages = 0
        max_pages = max(
            10,
            math.ceil((until - cursor) / (step * limit)) + 10,
        )

        while cursor < until:

            pages += 1

            if pages > max_pages:
                raise RuntimeError(
                    f"OHLCV pagination exceeded safety limit: {symbol} {timeframe}"
                )

            batch = await exchange.fetch_ohlcv(
                symbol,
                timeframe,
                since=cursor,
                limit=limit,
            )

            if not batch:
                break

            fresh = normalize_candles(batch)

            fresh = [
                row
                for row in fresh
                if cursor <= row[0] < until
            ]

            if not fresh:
                break

            rows.extend(fresh)

            last_timestamp = max(
                row[0]
                for row in fresh
            )

            next_cursor = last_timestamp + step

            if next_cursor <= cursor:
                raise RuntimeError(
                    f"OHLCV pagination stalled: {symbol} {timeframe}"
                )

            cursor = next_cursor

        normalized = normalize_candles(rows)

        result = [
            row
            for row in normalized
            if since <= row[0] < until
        ]

        db.executemany(
            """
            INSERT OR REPLACE INTO candles
            (cache_key,ts,o,h,l,c,v)
            VALUES(?,?,?,?,?,?,?)
            """,
            [
                (key, *row)
                for row in result
            ],
        )

        db.commit()

    return result


def make_trade(
    symbol: str,
    strategy: str,
    side: str,
    signal_candle: list,
    entry_bar: list,
    signal: dict,
    base_ms: int,
    fee: float,
    slippage: float,
    max_bars: int,
    candles: list[list],
    entry_index: int,
) -> dict:

    side = str(side).upper()

    if side not in ("LONG", "SHORT"):
        raise ValueError(f"Invalid trade side: {side}")

    if entry_index < 0 or entry_index >= len(candles):
        raise ValueError("Invalid entry index")

    if max_bars < 1:
        raise ValueError("max_bars must be positive")

    if not 0 <= fee < 0.1 or not 0 <= slippage < 0.1:
        raise ValueError("Invalid fee or slippage")

    entry_bar = normalize_candle(entry_bar)

    if entry_bar is None:
        raise ValueError("Invalid entry candle")

    signal_price = finite_float(signal.get("price"))
    signal_stop = finite_float(signal.get("stop_loss"))
    signal_target = finite_float(signal.get("take_profit"))

    if any(
        value is None or value <= 0
        for value in (signal_price, signal_stop, signal_target)
    ):
        raise ValueError("Invalid signal price levels")

    if side == "LONG":
        if not signal_stop < signal_price < signal_target:
            raise ValueError("Invalid LONG signal geometry")
    else:
        if not signal_target < signal_price < signal_stop:
            raise ValueError("Invalid SHORT signal geometry")

    raw_entry = entry_bar[1]

    fill = raw_entry * (
        1 + slippage if side == "LONG"
        else 1 - slippage
    )

    if fill <= 0:
        raise ValueError("Invalid entry fill")

    sl_distance = abs(signal_price - signal_stop)
    tp_distance = abs(signal_target - signal_price)

    if sl_distance <= 0 or tp_distance <= 0:
        raise ValueError("Invalid stop or target distance")

    if side == "LONG":
        stop = fill - sl_distance
        target = fill + tp_distance
    else:
        stop = fill + sl_distance
        target = fill - tp_distance

    if stop <= 0 or target <= 0:
        raise ValueError("Invalid adjusted SL/TP")

    end_index = min(
        len(candles),
        entry_index + max_bars,
    )

    if end_index <= entry_index:
        raise ValueError("No candles available after entry")

    exit_raw = None
    exit_timestamp = None
    outcome = "TIME_EXIT"

    for index in range(entry_index, end_index):

        bar = normalize_candle(candles[index])

        if bar is None:
            continue

        timestamp, open_price, high, low, close, _ = bar

        if side == "LONG":

            # Stop gaps are filled at the worse opening price.
            if open_price <= stop:
                exit_raw = open_price
                outcome = "LOSS"

            # A target gap is conservatively filled at target.
            elif open_price >= target:
                exit_raw = target
                outcome = "WIN"

            else:
                hit_stop = low <= stop
                hit_target = high >= target

                if hit_stop:
                    exit_raw = stop
                    outcome = "LOSS"

                elif hit_target:
                    exit_raw = target
                    outcome = "WIN"

        else:

            if open_price >= stop:
                exit_raw = open_price
                outcome = "LOSS"

            elif open_price <= target:
                exit_raw = target
                outcome = "WIN"

            else:
                hit_stop = high >= stop
                hit_target = low <= target

                if hit_stop:
                    exit_raw = stop
                    outcome = "LOSS"

                elif hit_target:
                    exit_raw = target
                    outcome = "WIN"

        if exit_raw is not None:
            # OHLCV cannot identify the exact intrabar exit time.
            # Candle close time is used for portfolio event ordering.
            exit_timestamp = timestamp + base_ms
            break

    if exit_raw is None:
        last_bar = normalize_candle(candles[end_index - 1])

        if last_bar is None:
            raise ValueError("Invalid final candle for time exit")

        exit_raw = last_bar[4]
        exit_timestamp = last_bar[0] + base_ms
        outcome = "TIME_EXIT"

    if side == "LONG":
        exit_fill = exit_raw * (1 - slippage)
        gross = (exit_fill - fill) / fill

        stop_exit_fill = stop * (1 - slippage)
        stop_gross_loss = max(
            0.0,
            (fill - stop_exit_fill) / fill,
        )

    else:
        exit_fill = exit_raw * (1 + slippage)
        gross = (fill - exit_fill) / fill

        stop_exit_fill = stop * (1 + slippage)
        stop_gross_loss = max(
            0.0,
            (stop_exit_fill - fill) / fill,
        )

    entry_fee = fee
    exit_fee = fee * (exit_fill / fill)

    net = gross - entry_fee - exit_fee

    # Effective stop risk includes estimated slippage and both fees.
    stop_exit_fee = fee * (stop_exit_fill / fill)

    effective_risk = (
        stop_gross_loss
        + fee
        + stop_exit_fee
    )

    if effective_risk <= 0 or not math.isfinite(effective_risk):
        raise ValueError("Invalid effective trade risk")

    r_multiple = net / effective_risk

    entry_timestamp = int(entry_bar[0])
    signal_timestamp = int(signal_candle[0])

    exit_time = datetime.fromtimestamp(
        exit_timestamp / 1000,
        timezone.utc,
    ).isoformat()

    entry_time = datetime.fromtimestamp(
        entry_timestamp / 1000,
        timezone.utc,
    ).isoformat()

    signal_time = datetime.fromtimestamp(
        signal_timestamp / 1000,
        timezone.utc,
    ).isoformat()

    headlines = signal.get("news_headlines", [])

    if isinstance(headlines, (list, tuple)):
        headlines = " | ".join(
            str(item) for item in headlines
        )
    else:
        headlines = str(headlines or "")

    risk_multiplier = finite_float(
        signal.get("suggested_risk_multiplier", 1.0),
        1.0,
    )

    risk_multiplier = min(
        1.0,
        max(0.0, risk_multiplier),
    )

    return {
        "symbol": symbol,
        "strategy": strategy,
        "side": side,
        "signal_time": signal_time,
        "entry_time": entry_time,
        "entry": round(fill, 12),
        "stop_loss": round(stop, 12),
        "take_profit": round(target, 12),
        "exit_time": exit_time,
        "exit": round(exit_fill, 12),
        "outcome": outcome,
        "gross_return_pct": gross * 100,
        "net_return_pct": net * 100,
        "risk_pct": effective_risk * 100,
        "risk_fraction": effective_risk,
        "r_multiple": r_multiple,
        "bars_held": max(
            1,
            int(
                (exit_timestamp - entry_timestamp) // base_ms
            ),
        ),
        "confidence_score": signal.get("confidence_score"),
        "quality": signal.get("quality", "HIGH"),
        "suggested_risk_multiplier": risk_multiplier,
        "regime": signal.get("regime"),
        "rsi": signal.get("rsi"),
        "vol_ratio": signal.get("vol_ratio"),
        "news_sentiment_band": signal.get(
            "news_sentiment_band",
            "unknown",
        ),
        "news_sentiment_score": signal.get(
            "news_sentiment_score",
            0,
        ),
        "news_count": signal.get("news_count", 0),
        "news_headlines": headlines,
        "reason": str(signal.get("reason", "")),
    }


def summarize(
    trades: list[dict],
    starting_capital: float,
    risk_pct: float,
    max_open_positions: int = 10,
    max_portfolio_risk: float = 0.05,
) -> dict:

    if starting_capital <= 0:
        raise ValueError("starting_capital must be positive")

    if not 0 < risk_pct <= 0.05:
        raise ValueError("risk_pct must be between 0 and 0.05")

    if max_open_positions < 1:
        raise ValueError("max_open_positions must be positive")

    if not 0 < max_portfolio_risk <= 0.25:
        raise ValueError("Invalid max_portfolio_risk")

    if risk_pct > max_portfolio_risk:
        raise ValueError("Per-trade risk exceeds portfolio risk limit")

    equity = float(starting_capital)
    peak = equity
    max_drawdown = 0.0

    wins = 0
    losses = 0
    breakeven = 0
    gross_profit = 0.0
    gross_loss = 0.0

    accepted = []
    open_positions = []
    equity_curve = []
    skipped = 0

    def realize_until(timestamp: float) -> None:
        nonlocal equity
        nonlocal peak
        nonlocal max_drawdown
        nonlocal wins
        nonlocal losses
        nonlocal breakeven
        nonlocal gross_profit
        nonlocal gross_loss

        due = [
            position
            for position in open_positions
            if position["exit_ts"] <= timestamp
        ]

        due.sort(
            key=lambda position: (
                position["exit_ts"],
                position["trade"]["symbol"],
            )
        )

        for position in due:

            trade = position["trade"]
            pnl = position["pnl"]

            equity += pnl

            trade["pnl_quote"] = round(pnl, 10)
            trade["equity_after"] = round(equity, 10)

            peak = max(peak, equity)

            drawdown = (
                (peak - equity) / peak
                if peak > 0
                else 0.0
            )

            max_drawdown = max(
                max_drawdown,
                drawdown,
            )

            equity_curve.append({
                "time": trade["exit_time"],
                "equity": round(equity, 10),
            })

            if pnl > 1e-12:
                wins += 1
                gross_profit += pnl

            elif pnl < -1e-12:
                losses += 1
                gross_loss += abs(pnl)

            else:
                breakeven += 1

            open_positions.remove(position)

    ordered = sorted(
        trades,
        key=lambda trade: (
            trade["entry_time"],
            trade["symbol"],
            trade["strategy"],
        ),
    )

    for trade in ordered:

        entry_ts = datetime.fromisoformat(
            trade["entry_time"]
        ).timestamp()

        exit_ts = datetime.fromisoformat(
            trade["exit_time"]
        ).timestamp()

        realize_until(entry_ts)

        trade["portfolio_status"] = "SKIPPED"
        trade["skip_reason"] = ""

        if exit_ts < entry_ts:
            trade["skip_reason"] = "invalid_exit_before_entry"
            skipped += 1
            continue

        if len(open_positions) >= max_open_positions:
            trade["skip_reason"] = "max_open_positions"
            skipped += 1
            continue

        multiplier = finite_float(
            trade.get("suggested_risk_multiplier", 1.0),
            1.0,
        )

        multiplier = min(
            1.0,
            max(0.0, multiplier),
        )

        applied_risk = risk_pct * multiplier

        current_open_risk = sum(
            position["risk_fraction"]
            for position in open_positions
        )

        if (
            applied_risk <= 0
            or current_open_risk + applied_risk
            > max_portfolio_risk + 1e-12
        ):
            trade["skip_reason"] = "portfolio_risk_limit"
            skipped += 1
            continue

        r_multiple = finite_float(
            trade.get("r_multiple")
        )

        if r_multiple is None:
            trade["skip_reason"] = "invalid_r_multiple"
            skipped += 1
            continue

        risk_cash = equity * applied_risk
        pnl = risk_cash * r_multiple

        if not math.isfinite(pnl):
            trade["skip_reason"] = "invalid_pnl"
            skipped += 1
            continue

        trade["portfolio_status"] = "ACCEPTED"
        trade["equity_at_entry"] = round(equity, 10)
        trade["risk_pct_applied"] = round(
            applied_risk * 100,
            6,
        )
        trade["pnl_quote"] = round(pnl, 10)

        accepted.append(trade)

        open_positions.append({
            "exit_ts": exit_ts,
            "pnl": pnl,
            "risk_fraction": applied_risk,
            "trade": trade,
        })

    realize_until(float("inf"))

    count = len(accepted)

    long_trades = [
        trade
        for trade in accepted
        if trade["side"] == "LONG"
    ]

    short_trades = [
        trade
        for trade in accepted
        if trade["side"] == "SHORT"
    ]

    long_wins = sum(
        float(trade["pnl_quote"]) > 1e-12
        for trade in long_trades
    )

    short_wins = sum(
        float(trade["pnl_quote"]) > 1e-12
        for trade in short_trades
    )

    net_profit = equity - starting_capital

    profit_factor = (
        gross_profit / gross_loss
        if gross_loss > 0
        else (
            None
            if gross_profit == 0
            else "Infinity"
        )
    )

    return {
        "trades": count,
        "candidate_trades": len(trades),
        "portfolio_skipped_trades": skipped,
        "wins": wins,
        "losses": losses,
        "breakeven": breakeven,
        "time_exits": sum(
            trade.get("outcome") == "TIME_EXIT"
            for trade in accepted
        ),
        "win_rate_pct": (
            wins / count * 100
            if count else 0.0
        ),
        "starting_capital": starting_capital,
        "ending_equity": equity,
        "net_profit": net_profit,
        "net_return_pct": (
            net_profit / starting_capital * 100
        ),
        "max_drawdown_pct": max_drawdown * 100,
        "profit_factor": profit_factor,
        "average_r": (
            sum(
                float(trade["r_multiple"])
                for trade in accepted
            ) / count
            if count else 0.0
        ),
        "average_net_trade_pct": (
            sum(
                float(trade["net_return_pct"])
                for trade in accepted
            ) / count
            if count else 0.0
        ),
        "long_trades": len(long_trades),
        "short_trades": len(short_trades),
        "long_win_rate_pct": (
            long_wins / len(long_trades) * 100
            if long_trades else 0.0
        ),
        "short_win_rate_pct": (
            short_wins / len(short_trades) * 100
            if short_trades else 0.0
        ),
        "max_open_positions": max_open_positions,
        "max_portfolio_risk_pct": max_portfolio_risk * 100,
        "equity_curve": equity_curve,
    }


def parse_args():
    parser = argparse.ArgumentParser(
        description="Backtest configured scanner strategies"
    )

    parser.add_argument(
        "--symbols",
        nargs="+",
        help="CCXT symbols, e.g. BTC/USDT:USDT",
    )

    parser.add_argument(
        "--top",
        type=int,
        default=0,
        help="Top N liquid markets when --symbols is omitted",
    )

    parser.add_argument(
        "--all-markets",
        action="store_true",
        help="Backtest all eligible markets unless config caps them",
    )

    parser.add_argument("--days", type=int, default=180)

    parser.add_argument(
        "--fee",
        type=float,
        default=0.0006,
        help="Taker fee per side",
    )

    parser.add_argument(
        "--slippage",
        type=float,
        default=0.0002,
        help="Adverse slippage per fill",
    )

    parser.add_argument("--capital", type=float, default=1000.0)
    parser.add_argument("--risk", type=float, default=0.01)
    parser.add_argument("--max-hold-bars", type=int, default=96)
    parser.add_argument("--max-open-positions", type=int, default=10)

    parser.add_argument(
        "--max-portfolio-risk",
        type=float,
        default=0.05,
    )

    parser.add_argument(
        "--news-history",
        default="news_history.json",
    )

    parser.add_argument(
        "--output",
        default="backtest_results",
    )

    parser.add_argument(
        "--cache",
        default="market_data_cache.sqlite",
    )

    parser.add_argument(
        "--config",
        default="config.yaml",
    )

    return parser.parse_args()


def validate_args(args) -> None:

    numeric_values = (
        args.capital,
        args.risk,
        args.fee,
        args.slippage,
        args.max_portfolio_risk,
    )

    if not all(
        math.isfinite(float(value))
        for value in numeric_values
    ):
        raise SystemExit("All numeric parameters must be finite")

    if args.days < 1:
        raise SystemExit("days must be at least 1")

    if args.capital <= 0:
        raise SystemExit("capital must be positive")

    if not 0 < args.risk <= 0.05:
        raise SystemExit("risk must be between 0 and 0.05")

    if args.max_hold_bars < 1:
        raise SystemExit("max-hold-bars must be positive")

    if args.top < 0:
        raise SystemExit("top cannot be negative")

    if args.max_open_positions < 1:
        raise SystemExit("max-open-positions must be positive")

    if not 0 < args.max_portfolio_risk <= 0.25:
        raise SystemExit("max-portfolio-risk must be >0 and <=0.25")

    if args.risk > args.max_portfolio_risk:
        raise SystemExit(
            "Per-trade risk cannot exceed max-portfolio-risk"
        )

    if not 0 <= args.fee < 0.1:
        raise SystemExit("fee must be between 0 and 0.1")

    if not 0 <= args.slippage < 0.1:
        raise SystemExit("slippage must be between 0 and 0.1")


def market_quote_volume(
    ticker: dict,
    market: dict,
) -> float:

    for key in ("quoteVolume", "turnover"):
        value = finite_float(ticker.get(key), 0.0)

        if value and value > 0:
            return value

    last = finite_float(ticker.get("last"), 0.0)
    base_volume = finite_float(ticker.get("baseVolume"), 0.0)
    contract_size = finite_float(
        market.get("contractSize"),
        1.0,
    )

    if contract_size is None or contract_size <= 0:
        contract_size = 1.0

    return max(
        0.0,
        last * base_volume * contract_size,
    )


def is_valid_market(
    market: dict,
    quote: str,
    market_type: str,
) -> bool:

    if not isinstance(market, dict):
        return False

    if market.get("active") is False:
        return False

    if str(market.get("quote", "")).upper() != quote:
        return False

    if market_type == "FUTURES":
        return bool(
            market.get("swap")
            and market.get("linear")
            and str(market.get("settle", "")).upper() == quote
        )

    return bool(market.get("spot"))


async def select_symbols(
    exchange: Any,
    args,
    exchange_cfg: dict,
    market_type: str,
) -> list[str]:

    quote = str(
        exchange_cfg.get("quote", "USDT")
    ).upper()

    if args.symbols:
        requested = args.symbols
    else:
        if not args.all_markets and args.top <= 0:
            raise SystemExit(
                "Provide --symbols, --all-markets, or --top"
            )

        try:
            tickers = await exchange.fetch_tickers()
        except Exception as exc:
            print(
                f"[WARN] fetch_tickers failed: {exc}. "
                "Volume ranking may be incomplete."
            )
            tickers = {}

        min_volume = finite_float(
            exchange_cfg.get("min_quote_volume_24h", 0),
            0.0,
        )

        ranked = []

        for symbol, market in exchange.markets.items():

            if not is_valid_market(
                market,
                quote,
                market_type,
            ):
                continue

            ticker = tickers.get(symbol) or {}

            if not isinstance(ticker, dict):
                ticker = {}

            volume = market_quote_volume(
                ticker,
                market,
            )

            if args.all_markets or volume >= min_volume:
                ranked.append((symbol, volume))

        ranked.sort(
            key=lambda item: item[1],
            reverse=True,
        )

        if args.all_markets:
            configured_cap = exchange_cfg.get("max_symbols")

            if configured_cap is None:
                requested = [
                    symbol for symbol, _ in ranked
                ]
            else:
                requested = [
                    symbol
                    for symbol, _ in ranked
                ][:max(0, int(configured_cap))]

        else:
            requested = [
                symbol
                for symbol, _ in ranked
            ][:args.top]

    valid = []

    for symbol in requested:

        market = exchange.markets.get(symbol)

        if not is_valid_market(
            market,
            quote,
            market_type,
        ):
            print(
                f"[WARN] Skipping invalid or incompatible symbol: {symbol}"
            )
            continue

        if symbol not in valid:
            valid.append(symbol)

    if not valid:
        raise RuntimeError(
            f"No valid {market_type} {quote} markets selected"
        )

    return valid


async def run():

    args = parse_args()
    validate_args(args)

    import ccxt.async_support as ccxt

    try:
        with open(args.config, "r", encoding="utf-8") as file:
            cfg = yaml.safe_load(file) or {}
    except OSError as exc:
        raise SystemExit(
            f"Cannot read config file {args.config}: {exc}"
        )

    if not isinstance(cfg, dict):
        raise SystemExit("Config root must be a YAML mapping")

    exchange_cfg = cfg.get("exchange", {}) or {}
    scanner_cfg = cfg.get("scanner", {}) or {}
    news_cfg = cfg.get("news", {}) or {}

    if not isinstance(exchange_cfg, dict):
        raise SystemExit("exchange config must be a mapping")

    if not isinstance(scanner_cfg, dict):
        raise SystemExit("scanner config must be a mapping")

    if not isinstance(news_cfg, dict):
        raise SystemExit("news config must be a mapping")

    market_type = str(
        exchange_cfg.get(
            "market_type",
            "FUTURES" if exchange_cfg.get("only_swap", True) else "SPOT",
        )
    ).upper()

    if market_type not in ("SPOT", "FUTURES"):
        raise SystemExit(
            "exchange.market_type must be SPOT or FUTURES"
        )

    exchange_id = exchange_cfg.get(
        "id",
        "kucoinfutures" if market_type == "FUTURES" else "kucoin",
    )

    if not hasattr(ccxt, exchange_id):
        raise SystemExit(
            f"Unknown CCXT exchange: {exchange_id}"
        )

    exchange_cls = getattr(ccxt, exchange_id)

    default_type = (
        "swap" if market_type == "FUTURES"
        else "spot"
    )

    exchange = exchange_cls({
        "enableRateLimit": True,
        "options": {
            "defaultType": default_type,
        },
    })

    trades = []
    symbols = []
    symbols_with_sufficient_history = 0
    symbols_insufficient_history = 0
    symbols_failed = 0

    try:

        timeframe = scanner_cfg.get(
            "timeframe",
            "15m",
        )

        htf = scanner_cfg.get(
            "htf_timeframe",
            "1h",
        )

        base_ms = tf_ms(timeframe)
        higher_ms = tf_ms(htf) if htf else None

        await exchange.load_markets()

        symbols = await select_symbols(
            exchange,
            args,
            exchange_cfg,
            market_type,
        )

        print(
            f"[INFO] Selected {len(symbols)} "
            f"{market_type} symbols."
        )

        strategy_entries = []

        for entry in scanner_cfg.get("strategies", []):

            if not isinstance(entry, dict):
                continue

            name = entry.get("name")

            if not name:
                continue

            params = entry.get("params", {}) or {}

            if not isinstance(params, dict):
                raise ValueError(
                    f"Invalid strategy params: {name}"
                )

            params = dict(params)

            # Market type is controlled by the selected exchange configuration.
            params["market_type"] = market_type

            strategy_entries.append((
                name,
                get_strategy(name),
                params,
            ))

        if not strategy_entries:
            raise SystemExit(
                "No strategies configured in scanner.strategies"
            )

        news_enabled = bool(
            news_cfg.get("enabled", True)
        )

        news_history = (
            load_news_history(args.news_history)
            if news_enabled
            else []
        )

        if not isinstance(news_history, list):
            news_history = []

        news_history = [
            item for item in news_history
            if isinstance(item, dict)
        ]

        archive_times = [
            int(item["available_at"])
            for item in news_history
            if finite_float(item.get("available_at")) is not None
        ]

        archive_start = (
            min(archive_times)
            if archive_times
            else None
        )

        historical_news_cfg = dict(news_cfg)

        if not news_history:
            historical_news_cfg["enabled"] = False

        news_market_coverage = (
            "partial_archive"
            if news_history
            else "unavailable_no_historical_archive"
        )

        until = int(exchange.milliseconds())
        since = until - args.days * DAY_MS

        for symbol in symbols:

            print(
                f"[DATA] {symbol}: downloading "
                f"{timeframe}"
                + (f" + {htf}" if htf else "")
            )

            try:

                base = await fetch_history(
                    exchange,
                    symbol,
                    timeframe,
                    since - 250 * base_ms,
                    until,
                    cache_path=args.cache,
                )

                higher = []

                if htf and higher_ms:
                    higher = await fetch_history(
                        exchange,
                        symbol,
                        htf,
                        since - 250 * higher_ms,
                        until,
                        cache_path=args.cache,
                    )

                # Exclude unfinished candles.
                base = [
                    row for row in base
                    if row[0] + base_ms <= until
                ]

                if higher_ms:
                    higher = [
                        row for row in higher
                        if row[0] + higher_ms <= until
                    ]

                base = normalize_candles(base)
                higher = normalize_candles(higher)

                if len(base) < 220:
                    symbols_insufficient_history += 1

                    print(
                        f"[WARN] {symbol}: insufficient base history "
                        f"({len(base)} candles)"
                    )
                    continue

                if htf and len(higher) < 55:
                    symbols_insufficient_history += 1

                    print(
                        f"[WARN] {symbol}: insufficient HTF history "
                        f"({len(higher)} candles)"
                    )
                    continue

                symbols_with_sufficient_history += 1

                first_index = next(
                    (
                        index
                        for index, candle in enumerate(base)
                        if candle[0] >= since
                    ),
                    len(base),
                )

                start_index = max(
                    220,
                    first_index,
                )

                for name, strategy_fn, params in strategy_entries:

                    busy_until_index = -1
                    candidates = []

                    last_index = len(base) - args.max_hold_bars

                    for index in range(
                        start_index,
                        last_index,
                    ):

                        if index <= busy_until_index:
                            continue

                        signal_candle = base[index]
                        signal_ts = signal_candle[0] + base_ms

                        # The strategy uses the penultimate candle as
                        # its latest closed candle.
                        base_window = (
                            base[:index + 1]
                            + [base[index]]
                        )

                        higher_window = None

                        if higher_ms:

                            closed_higher = [
                                candle
                                for candle in higher
                                if candle[0] + higher_ms <= signal_ts
                            ]

                            if not closed_higher:
                                continue

                            higher_window = (
                                closed_higher
                                + [closed_higher[-1]]
                            )

                        signal = strategy_fn(
                            symbol,
                            base_window,
                            timeframe,
                            higher_window,
                            htf,
                            params,
                        )

                        if not signal:
                            continue

                        if not isinstance(signal, dict):
                            raise ValueError(
                                f"{name} returned an invalid signal"
                            )

                        side = str(
                            signal.get("side", "")
                        ).upper()

                        if side not in ("LONG", "SHORT"):
                            continue

                        if market_type == "SPOT" and side == "SHORT":
                            continue

                        signal_ts_sec = int(signal_ts / 1000)

                        if (
                            archive_start is None
                            or signal_ts_sec < archive_start
                        ):

                            news_assessment = {
                                "band": "unknown",
                                "score": 0,
                                "count": 0,
                                "block": False,
                                "headlines": [],
                            }

                            signal_news_cfg = dict(
                                historical_news_cfg
                            )

                            signal_news_cfg["enabled"] = False

                        else:

                            news_assessment = assess_symbol_at(
                                symbol,
                                news_history,
                                signal_ts_sec,
                                enabled=news_enabled,
                            )

                            signal_news_cfg = historical_news_cfg

                        signal = apply_news_overlay(
                            signal,
                            news_assessment,
                            signal_news_cfg,
                        )

                        if not signal:
                            continue

                        signal["side"] = side

                        trade = make_trade(
                            symbol,
                            name,
                            side,
                            signal_candle,
                            base[index + 1],
                            signal,
                            base_ms,
                            args.fee,
                            args.slippage,
                            args.max_hold_bars,
                            base,
                            index + 1,
                        )

                        trade["market_type"] = market_type

                        regime_data = historical_regime(
                            base,
                            index,
                            signal,
                        )

                        if isinstance(regime_data, dict):
                            trade.update(regime_data)

                        candidates.append(trade)

                        exit_timestamp = int(
                            datetime.fromisoformat(
                                trade["exit_time"]
                            ).timestamp() * 1000
                        )

                        # Do not create overlapping trades for the
                        # same symbol and strategy.
                        busy_until_index = next(
                            (
                                j
                                for j in range(index + 1, len(base))
                                if base[j][0] >= exit_timestamp
                            ),
                            len(base) - 1,
                        )

                    trades.extend(candidates)

            except Exception as exc:
                symbols_failed += 1

                print(
                    f"[ERROR] {symbol}: {type(exc).__name__}: {exc}"
                )

                continue

    finally:
        await exchange.close()

    trades.sort(
        key=lambda trade: (
            trade["entry_time"],
            trade["symbol"],
            trade["strategy"],
        )
    )

    summary = summarize(
        trades,
        args.capital,
        args.risk,
        max_open_positions=args.max_open_positions,
        max_portfolio_risk=args.max_portfolio_risk,
    )

    summary.update({
        "tested_days": args.days,
        "symbols_requested": len(symbols),
        "symbols_scanned": len(symbols),
        "symbols_with_sufficient_history": symbols_with_sufficient_history,
        "symbols_insufficient_history": symbols_insufficient_history,
        "symbols_failed": symbols_failed,
        "history_coverage_pct": (
            symbols_with_sufficient_history / len(symbols) * 100
            if symbols else 0.0
        ),
        "market_type": market_type,
        "timeframe": timeframe,
        "higher_timeframe": htf,
        "fee_per_side": args.fee,
        "slippage_per_fill": args.slippage,
        "risk_per_trade": args.risk,
        "news_history_file": args.news_history,
        "news_historical_coverage": news_market_coverage,
        "news_archive_items": len(news_history),
        "news_archive_first_seen_utc": (
            datetime.fromtimestamp(
                archive_start,
                timezone.utc,
            ).isoformat()
            if archive_start is not None
            else None
        ),
        "portfolio_model": (
            "Event-driven realized-equity simulator with "
            "concurrent-position and combined-open-risk limits. "
            "No intrabar mark-to-market equity."
        ),
    })

    if news_history:
        summary["news_note"] = (
            "Partial archive only. Historical news was applied only "
            "after its first archived observation and subject to "
            "the available timestamp checks. Earlier signals have "
            "unknown news context."
        )
    else:
        summary["news_note"] = (
            "No timestamped historical news archive was available. "
            "Historical news context is unknown and no historical "
            "news overlay was applied."
        )

    os.makedirs(
        os.path.dirname(args.output) or ".",
        exist_ok=True,
    )

    csv_path = args.output + "_trades.csv"
    json_path = args.output + "_summary.json"

    with open(
        csv_path,
        "w",
        newline="",
        encoding="utf-8-sig",
    ) as file:

        if trades:
            fieldnames = list(trades[0].keys())

            writer = csv.DictWriter(
                file,
                fieldnames=fieldnames,
                extrasaction="ignore",
            )

            writer.writeheader()
            writer.writerows(trades)

        else:
            file.write(
                "symbol,strategy,side,entry_time,exit_time,"
                "outcome,pnl_quote\n"
            )

    with open(
        json_path,
        "w",
        encoding="utf-8",
    ) as file:

        json.dump(
            summary,
            file,
            ensure_ascii=False,
            indent=2,
            allow_nan=False,
        )

    if not trades:
        print(
            "[WARN] No trades generated. "
            "Review strategy filters, symbols and available history."
        )

    print("\n========== BACKTEST SUMMARY ==========")

    keys = (
        "trades",
        "candidate_trades",
        "portfolio_skipped_trades",
        "wins",
        "losses",
        "time_exits",
        "win_rate_pct",
        "starting_capital",
        "ending_equity",
        "net_profit",
        "net_return_pct",
        "max_drawdown_pct",
        "profit_factor",
        "average_r",
        "long_trades",
        "short_trades",
        "long_win_rate_pct",
        "short_win_rate_pct",
        "symbols_scanned",
        "symbols_with_sufficient_history",
        "symbols_insufficient_history",
        "symbols_failed",
        "history_coverage_pct",
    )

    for key in keys:
        value = summary.get(key)

        if isinstance(value, float):
            print(f"{key}: {value:.4f}")
        else:
            print(f"{key}: {value}")

    print(f"Saved: {csv_path}")
    print(f"Saved: {json_path}")


if __name__ == "__main__":
    asyncio.run(run())
